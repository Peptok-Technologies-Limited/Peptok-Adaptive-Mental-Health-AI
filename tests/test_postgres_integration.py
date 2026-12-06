from __future__ import annotations

import os
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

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
		revocation_migration = connection.execute("""
			SELECT checksum_sha256 FROM pamha.schema_migrations
			WHERE version = '002_token_revocations'
		""").fetchone()
	assert migration is not None
	assert len(migration[0]) == 64
	assert revocation_migration is not None
	assert len(revocation_migration[0]) == 64

	tenant_dsns: dict[str, str] = {}
	revocation_reader_dsns: dict[str, str] = {}
	revocation_writer_dsns: dict[str, str] = {}
	revocation_maintenance_dsns: dict[str, str] = {}
	with psycopg.connect(admin_dsn) as connection:
		for suffix in ("a", "b"):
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
