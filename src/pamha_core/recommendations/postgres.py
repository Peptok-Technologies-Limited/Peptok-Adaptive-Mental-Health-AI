from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from psycopg import errors
from psycopg.types.json import Jsonb

from ..data.postgres import PostgresDatabase
from .storage import SQLiteRecommendationRepository


class PostgresRecommendationRepository:
	"""RecommendationRepository backed by tenant-role PostgreSQL and RLS."""

	requires_coordinated_deletion = True

	def __init__(self, database: PostgresDatabase):
		self.database = database

	@staticmethod
	def _timestamp(value: datetime | None = None) -> datetime:
		timestamp = value or datetime.now(timezone.utc)
		if timestamp.tzinfo is None or timestamp.utcoffset() is None:
			raise ValueError("timestamps must include a timezone")
		return timestamp.astimezone(timezone.utc)

	@staticmethod
	def _deserialize(row: dict[str, Any]) -> dict[str, Any]:
		record = dict(row["data_json"])
		record.update({
			"record_version": row["record_version"],
			"created_at": row["created_at"].isoformat(),
			"updated_at": row["updated_at"].isoformat(),
		})
		if row["expires_at"] is not None:
			record["expires_at"] = row["expires_at"].isoformat()
		return record

	@staticmethod
	def _audit(
		connection: Any,
		tenant_id: str,
		actor_ref: str,
		event_type: str,
		record_type: str,
		record_id: str,
		occurred_at: datetime,
	) -> None:
		connection.execute("""
			INSERT INTO pamha.recommendation_audit_events
				(tenant_id, actor_ref, event_type, record_type, record_id, occurred_at)
			VALUES (%s, %s, %s, %s, %s, %s)
		""", (tenant_id, actor_ref, event_type, record_type, record_id, occurred_at))

	def create(
		self, tenant_id: str, record_type: str, record_id: str, owner_ref: str | None,
		data: dict[str, Any], *, actor_ref: str, retain_history: bool = False,
		expires_at: datetime | None = None,
	) -> dict[str, Any]:
		SQLiteRecommendationRepository._validate_scope(
			tenant_id, record_type, record_id, actor_ref,
		)
		if owner_ref is not None and (not isinstance(owner_ref, str) or not owner_ref.strip()):
			raise ValueError("owner_ref must be a non-empty string when provided")
		serialized = SQLiteRecommendationRepository._validate_data(data)
		now = self._timestamp()
		expiry = self._timestamp(expires_at) if expires_at is not None else None
		try:
			with self.database.connection_for_tenant(tenant_id) as connection:
				connection.execute("""
					INSERT INTO pamha.recommendation_records (
						tenant_id, record_type, record_id, owner_ref, record_version,
						created_at, updated_at, expires_at, data_json
					) VALUES (%s, %s, %s, %s, 1, %s, %s, %s, %s)
				""", (
					tenant_id, record_type, record_id, owner_ref, now, now, expiry,
					Jsonb(json.loads(serialized)),
				))
				self._audit(connection, tenant_id, actor_ref, "created", record_type, record_id, now)
				if retain_history:
					connection.execute("""
						INSERT INTO pamha.recommendation_record_history (
							tenant_id, record_type, record_id, owner_ref, record_version,
							recorded_at, data_json
						) VALUES (%s, %s, %s, %s, 1, %s, %s)
					""", (
						tenant_id, record_type, record_id, owner_ref, now,
						Jsonb(json.loads(serialized)),
					))
		except errors.UniqueViolation as exc:
			raise ValueError(f"Duplicate {record_type} record_id: {record_id}") from exc
		return self.get(tenant_id, record_type, record_id) or {}

	def get(
		self, tenant_id: str, record_type: str, record_id: str, *,
		owner_ref: str | None = None,
	) -> dict[str, Any] | None:
		query = """
			SELECT * FROM pamha.recommendation_records
			WHERE tenant_id = %s AND record_type = %s AND record_id = %s
				AND (expires_at IS NULL OR expires_at > %s)
		"""
		values: list[Any] = [tenant_id, record_type, record_id, self._timestamp()]
		if owner_ref is not None:
			query += " AND owner_ref = %s"
			values.append(owner_ref)
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute(query, values).fetchone()
		return self._deserialize(row) if row else None

	def list(
		self, tenant_id: str, record_type: str, *, owner_ref: str | None = None,
		include_all_owners: bool = False, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
			raise ValueError("limit must be between 1 and 500")
		query = """
			SELECT * FROM pamha.recommendation_records
			WHERE tenant_id = %s AND record_type = %s
				AND (expires_at IS NULL OR expires_at > %s)
		"""
		values: list[Any] = [tenant_id, record_type, self._timestamp()]
		if owner_ref is not None:
			query += " AND owner_ref = %s"
			values.append(owner_ref)
		elif not include_all_owners:
			query += " AND owner_ref IS NULL"
		query += " ORDER BY updated_at DESC, record_id LIMIT %s"
		values.append(limit)
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute(query, values).fetchall()
		return tuple(self._deserialize(row) for row in rows)

	def update(
		self, tenant_id: str, record_type: str, record_id: str, data: dict[str, Any], *,
		expected_version: int, actor_ref: str, owner_ref: str | None = None,
		retain_history: bool = False, expires_at: datetime | None = None,
	) -> dict[str, Any]:
		SQLiteRecommendationRepository._validate_scope(
			tenant_id, record_type, record_id, actor_ref,
		)
		if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 1:
			raise ValueError("expected_version must be a positive integer")
		if owner_ref is not None and (not isinstance(owner_ref, str) or not owner_ref.strip()):
			raise ValueError("owner_ref must be a non-empty string when provided")
		serialized = SQLiteRecommendationRepository._validate_data(data)
		now = self._timestamp()
		expiry = self._timestamp(expires_at) if expires_at is not None else None
		with self.database.connection_for_tenant(tenant_id) as connection:
			query = """
				SELECT * FROM pamha.recommendation_records
				WHERE tenant_id = %s AND record_type = %s AND record_id = %s
			"""
			values: list[Any] = [tenant_id, record_type, record_id]
			if owner_ref is not None:
				query += " AND owner_ref = %s"
				values.append(owner_ref)
			row = connection.execute(query + " FOR UPDATE", values).fetchone()
			if row is None:
				raise ValueError(f"Unknown {record_type} record_id: {record_id}")
			if row["record_version"] != expected_version:
				raise ValueError("Record version conflict; reload before updating")
			next_version = expected_version + 1
			if retain_history:
				connection.execute("""
					INSERT INTO pamha.recommendation_record_history (
						tenant_id, record_type, record_id, owner_ref, record_version,
						recorded_at, data_json
					) VALUES (%s, %s, %s, %s, %s, %s, %s)
					ON CONFLICT DO NOTHING
				""", (
					tenant_id, record_type, record_id, row["owner_ref"],
					row["record_version"], now, row["data_json"],
				))
				connection.execute("""
					INSERT INTO pamha.recommendation_record_history (
						tenant_id, record_type, record_id, owner_ref, record_version,
						recorded_at, data_json
					) VALUES (%s, %s, %s, %s, %s, %s, %s)
				""", (
					tenant_id, record_type, record_id, row["owner_ref"],
					next_version, now, Jsonb(json.loads(serialized)),
				))
			connection.execute("""
				UPDATE pamha.recommendation_records
				SET record_version = %s, updated_at = %s, expires_at = %s, data_json = %s
				WHERE tenant_id = %s AND record_type = %s AND record_id = %s
			""", (
				next_version, now, expiry, Jsonb(json.loads(serialized)),
				tenant_id, record_type, record_id,
			))
			self._audit(connection, tenant_id, actor_ref, "updated", record_type, record_id, now)
		return self.get(tenant_id, record_type, record_id, owner_ref=owner_ref) or {}

	def delete(
		self, tenant_id: str, record_type: str, record_id: str, *,
		actor_ref: str, owner_ref: str | None = None,
	) -> bool:
		SQLiteRecommendationRepository._validate_scope(
			tenant_id, record_type, record_id, actor_ref,
		)
		now = self._timestamp()
		with self.database.connection_for_tenant(tenant_id) as connection:
			query = """
				DELETE FROM pamha.recommendation_records
				WHERE tenant_id = %s AND record_type = %s AND record_id = %s
			"""
			values: list[Any] = [tenant_id, record_type, record_id]
			if owner_ref is not None:
				query += " AND owner_ref = %s"
				values.append(owner_ref)
			cursor = connection.execute(query, values)
			if cursor.rowcount:
				connection.execute("""
					DELETE FROM pamha.recommendation_record_history
					WHERE tenant_id = %s AND record_type = %s AND record_id = %s
				""", (tenant_id, record_type, record_id))
				self._audit(connection, tenant_id, actor_ref, "deleted", record_type, record_id, now)
		return cursor.rowcount > 0

	def audit_events(self, tenant_id: str, *, limit: int = 100) -> tuple[dict[str, Any], ...]:
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
			raise ValueError("limit must be between 1 and 500")
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute("""
				SELECT actor_ref, event_type, record_type, record_id, occurred_at
				FROM pamha.recommendation_audit_events
				WHERE tenant_id = %s
				ORDER BY event_id DESC LIMIT %s
			""", (tenant_id, limit)).fetchall()
		return tuple({
			**row, "occurred_at": row["occurred_at"].isoformat(),
		} for row in rows)

	def purge_expired(
		self, now: datetime | None = None, *, tenant_id: str | None = None,
	) -> int:
		if tenant_id is None or not tenant_id.strip():
			raise ValueError("tenant_id is required for tenant-scoped expiry")
		timestamp = self._timestamp(now)
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute("""
				SELECT record_type, record_id
				FROM pamha.recommendation_records
				WHERE tenant_id = %s AND expires_at IS NOT NULL AND expires_at <= %s
				FOR UPDATE
			""", (tenant_id, timestamp)).fetchall()
			for row in rows:
				connection.execute("""
					DELETE FROM pamha.recommendation_record_history
					WHERE tenant_id = %s AND record_type = %s AND record_id = %s
				""", (tenant_id, row["record_type"], row["record_id"]))
				self._audit(
					connection, tenant_id, "system:retention", "expired",
					row["record_type"], row["record_id"], timestamp,
				)
			connection.execute("""
				DELETE FROM pamha.recommendation_records
				WHERE tenant_id = %s AND expires_at IS NOT NULL AND expires_at <= %s
			""", (tenant_id, timestamp))
		return len(rows)

	def join_support_group(
		self, tenant_id: str, membership_id: str, subject_ref: str,
		expected_version: int, actor_ref: str,
	) -> dict[str, Any]:
		SQLiteRecommendationRepository._validate_scope(
			tenant_id, "group_membership", membership_id, actor_ref,
		)
		if not isinstance(subject_ref, str) or not subject_ref.strip():
			raise ValueError("subject_ref is required")
		if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 1:
			raise ValueError("expected_version must be a positive integer")
		now = self._timestamp()
		with self.database.connection_for_tenant(tenant_id) as connection:
			member_row = connection.execute("""
				SELECT * FROM pamha.recommendation_records
				WHERE tenant_id = %s AND record_type = 'group_membership'
					AND record_id = %s AND owner_ref = %s
					AND (expires_at IS NULL OR expires_at > %s)
				FOR UPDATE
			""", (tenant_id, membership_id, subject_ref, now)).fetchone()
			if member_row is None:
				raise ValueError("Group membership not found")
			if member_row["record_version"] != expected_version:
				raise ValueError("Record version conflict; reload before updating")
			membership = member_row["data_json"]
			if membership.get("status") != "approved":
				raise ValueError("Only approved membership requests can be joined")
			group_row = connection.execute("""
				SELECT data_json FROM pamha.recommendation_records
				WHERE tenant_id = %s AND record_type = 'support_group' AND record_id = %s
			""", (tenant_id, membership.get("group_id"))).fetchone()
			if group_row is None:
				raise ValueError("Support group not found")
			group = group_row["data_json"]
			if group.get("status") != "active" or group.get("availability_status") != "available":
				raise PermissionError("Group is not accepting members")
			active_count = connection.execute("""
				SELECT count(*) AS count
				FROM pamha.recommendation_records
				WHERE tenant_id = %s AND record_type = 'group_membership'
					AND data_json->>'group_id' = %s
					AND data_json->>'status' IN ('approved', 'joined')
					AND (expires_at IS NULL OR expires_at > %s)
			""", (tenant_id, group["group_id"], now)).fetchone()["count"]
			if group.get("capacity") is not None and active_count > group["capacity"]:
				raise PermissionError("Group capacity has been reached")
			membership = {**membership, "status": "joined", "status_changed_at": now.isoformat()}
			connection.execute("""
				UPDATE pamha.recommendation_records
				SET record_version = record_version + 1, updated_at = %s, data_json = %s
				WHERE tenant_id = %s AND record_type = 'group_membership'
					AND record_id = %s AND owner_ref = %s AND record_version = %s
			""", (
				now, Jsonb(membership), tenant_id, membership_id, subject_ref, expected_version,
			))
			self._audit(
				connection, tenant_id, actor_ref, "joined", "group_membership", membership_id, now,
			)
			row = connection.execute("""
				SELECT * FROM pamha.recommendation_records
				WHERE tenant_id = %s AND record_type = 'group_membership' AND record_id = %s
			""", (tenant_id, membership_id)).fetchone()
		return self._deserialize(row)

	def delete_subject(self, tenant_id: str, subject_ref: str, *, actor_ref: str) -> int:
		SQLiteRecommendationRepository._validate_scope(
			tenant_id, "subject", subject_ref, actor_ref,
		)
		now = self._timestamp()
		with self.database.connection_for_tenant(tenant_id) as connection:
			tombstone = connection.execute("""
				SELECT 1 FROM pamha.subject_tombstones
				WHERE tenant_id = %s AND subject_ref = %s
			""", (tenant_id, subject_ref)).fetchone()
			if tombstone is None:
				raise PermissionError("Subject deletion requires a durable tombstone")
			rows = connection.execute("""
				SELECT record_type, record_id FROM pamha.recommendation_records
				WHERE tenant_id = %s AND owner_ref = %s
				FOR UPDATE
			""", (tenant_id, subject_ref)).fetchall()
			for row in rows:
				connection.execute("""
					DELETE FROM pamha.recommendation_record_history
					WHERE tenant_id = %s AND record_type = %s AND record_id = %s
				""", (tenant_id, row["record_type"], row["record_id"]))
				self._audit(
					connection, tenant_id, actor_ref, "subject_erased",
					row["record_type"], row["record_id"], now,
				)
			connection.execute("""
				DELETE FROM pamha.recommendation_records
				WHERE tenant_id = %s AND owner_ref = %s
			""", (tenant_id, subject_ref))
		return len(rows)

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT EXISTS (
					SELECT 1 FROM pamha.recommendation_records
					WHERE tenant_id = %s AND owner_ref = %s
					UNION ALL
					SELECT 1 FROM pamha.recommendation_record_history
					WHERE tenant_id = %s AND owner_ref = %s
				) AS present
			""", (tenant_id, subject_ref, tenant_id, subject_ref)).fetchone()
		return row["present"] is True
