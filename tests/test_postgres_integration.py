from __future__ import annotations

import os
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import psycopg
import pytest
from psycopg import errors, sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo

from pamha_core.data.deletion import (
	PostgresDeletionCoordinator,
	RecommendationDeletionTarget,
	ScoreDeletionTarget,
)
from pamha_core.data.migrate_postgres import apply_postgres_migrations
from pamha_core.data.postgres import PostgresDatabase
from pamha_core.recommendations.postgres import PostgresRecommendationRepository
from pamha_core.score.contracts import ScoreStatus, WellbeingScoreResult
from pamha_core.score.postgres import PostgresScoreRepository


def _dsn_for_role(admin_dsn: str, role: str, password: str) -> str:
	return make_conninfo(admin_dsn, user=role, password=password, sslmode="disable")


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
	assert migration is not None
	assert len(migration[0]) == 64

	tenant_dsns: dict[str, str] = {}
	with psycopg.connect(admin_dsn) as connection:
		for suffix in ("a", "b"):
			tenant_id = f"synthetic-tenant-{suffix}-{uuid.uuid4().hex[:8]}"
			role = f"pamha_test_{uuid.uuid4().hex[:16]}"
			password = uuid.uuid4().hex + uuid.uuid4().hex
			connection.execute(sql.SQL(
				"CREATE ROLE {} LOGIN PASSWORD {}",
			).format(sql.Identifier(role), sql.Literal(password)))
			connection.execute(sql.SQL("GRANT pamha_runtime TO {}").format(sql.Identifier(role)))
			connection.execute("""
				INSERT INTO pamha.tenant_database_roles(database_role, tenant_id)
				VALUES (%s, %s)
			""", (role, tenant_id))
			tenant_dsns[tenant_id] = _dsn_for_role(admin_dsn, role, password)

	class CredentialProvider:
		def dsn_for_tenant(self, tenant_id: str) -> str:
			return tenant_dsns[tenant_id]

	database = PostgresDatabase(
		CredentialProvider(), environment="testing", max_pool_size=1,
	)
	yield (
		database,
		PostgresRecommendationRepository(database),
		PostgresScoreRepository(database),
		tuple(tenant_dsns),
	)
	database.close()


def test_postgres_repositories_enforce_tenant_rls_and_coordinated_erasure(postgres_repositories):
	database, recommendations, scores, tenants = postgres_repositories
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
