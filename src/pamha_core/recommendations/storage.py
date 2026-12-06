from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Protocol

from ..storage_security import require_local_sqlite
from ..timeouts import connect_sqlite


class RecommendationRepository(Protocol):
	def create(
		self, tenant_id: str, record_type: str, record_id: str, owner_ref: str | None,
		data: dict[str, Any], *, actor_ref: str, retain_history: bool = False,
		expires_at: datetime | None = None,
	) -> dict[str, Any]: ...
	def get(
		self, tenant_id: str, record_type: str, record_id: str, *,
		owner_ref: str | None = None,
	) -> dict[str, Any] | None: ...
	def list(
		self, tenant_id: str, record_type: str, *, owner_ref: str | None = None,
		include_all_owners: bool = False, limit: int = 100,
	) -> tuple[dict[str, Any], ...]: ...
	def update(
		self, tenant_id: str, record_type: str, record_id: str, data: dict[str, Any], *,
		expected_version: int, actor_ref: str, owner_ref: str | None = None,
		retain_history: bool = False, expires_at: datetime | None = None,
	) -> dict[str, Any]: ...
	def delete(
		self, tenant_id: str, record_type: str, record_id: str, *,
		actor_ref: str, owner_ref: str | None = None,
	) -> bool: ...
	def audit_events(self, tenant_id: str, *, limit: int = 100) -> tuple[dict[str, Any], ...]: ...
	def purge_expired(
		self, now: datetime | None = None, *, tenant_id: str | None = None,
	) -> int: ...
	def join_support_group(
		self, tenant_id: str, membership_id: str, subject_ref: str,
		expected_version: int, actor_ref: str,
	) -> dict[str, Any]: ...
	def delete_subject(self, tenant_id: str, subject_ref: str, *, actor_ref: str) -> int: ...
	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool: ...


class SQLiteRecommendationRepository:
	"""Tenant-scoped JSON storage with optimistic updates and metadata-only auditing."""

	def __init__(self, path: Path):
		require_local_sqlite("PAMHA_ENVIRONMENT")
		self.path = Path(path).resolve()
		self.path.parent.mkdir(parents=True, exist_ok=True)
		with self._connect() as connection:
			connection.execute("PRAGMA journal_mode=WAL")
			connection.execute("""CREATE TABLE IF NOT EXISTS recommendation_records (
				tenant_id TEXT NOT NULL,
				record_type TEXT NOT NULL,
				record_id TEXT NOT NULL,
				owner_ref TEXT,
				record_version INTEGER NOT NULL,
				created_at TEXT NOT NULL,
				updated_at TEXT NOT NULL,
				expires_at TEXT,
				data_json TEXT NOT NULL,
				PRIMARY KEY (tenant_id, record_type, record_id)
			)""")
			connection.execute("""CREATE INDEX IF NOT EXISTS recommendation_owner_idx
				ON recommendation_records(tenant_id, record_type, owner_ref, updated_at DESC)""")
			connection.execute("""CREATE TABLE IF NOT EXISTS recommendation_record_history (
				tenant_id TEXT NOT NULL,
				record_type TEXT NOT NULL,
				record_id TEXT NOT NULL,
				record_version INTEGER NOT NULL,
				recorded_at TEXT NOT NULL,
				data_json TEXT NOT NULL,
				PRIMARY KEY (tenant_id, record_type, record_id, record_version)
			)""")
			connection.execute("""CREATE TABLE IF NOT EXISTS recommendation_audit_events (
				event_id INTEGER PRIMARY KEY AUTOINCREMENT,
				tenant_id TEXT NOT NULL,
				actor_ref TEXT NOT NULL,
				event_type TEXT NOT NULL,
				record_type TEXT NOT NULL,
				record_id TEXT NOT NULL,
				occurred_at TEXT NOT NULL
			)""")
			connection.execute("""CREATE INDEX IF NOT EXISTS recommendation_audit_idx
				ON recommendation_audit_events(tenant_id, event_id DESC)""")

	@contextmanager
	def _connect(self) -> Iterator[sqlite3.Connection]:
		connection = connect_sqlite(self.path, timeout_seconds=10)
		connection.row_factory = sqlite3.Row
		connection.execute("PRAGMA foreign_keys=ON")
		try:
			with connection:
				yield connection
		finally:
			connection.close()

	@staticmethod
	def _validate_scope(tenant_id: str, record_type: str, record_id: str, actor_ref: str) -> None:
		for name, value in (
			("tenant_id", tenant_id), ("record_type", record_type),
			("record_id", record_id), ("actor_ref", actor_ref),
		):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{name} must be a non-empty string")

	@staticmethod
	def _validate_data(data: dict[str, Any]) -> str:
		if not isinstance(data, dict):
			raise ValueError("record data must be an object")
		try:
			return json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False)
		except (TypeError, ValueError) as error:
			raise ValueError("record data must contain finite JSON values") from error

	@staticmethod
	def _timestamp(value: datetime | None = None) -> str:
		timestamp = value or datetime.now(timezone.utc)
		if timestamp.tzinfo is None or timestamp.utcoffset() is None:
			raise ValueError("timestamps must include a timezone")
		return timestamp.astimezone(timezone.utc).isoformat()

	@staticmethod
	def _deserialize(row: sqlite3.Row) -> dict[str, Any]:
		record = json.loads(row["data_json"])
		record.update({
			"record_version": row["record_version"],
			"created_at": row["created_at"],
			"updated_at": row["updated_at"],
		})
		if row["expires_at"] is not None:
			record["expires_at"] = row["expires_at"]
		return record

	def _audit(
		self, connection: sqlite3.Connection, tenant_id: str, actor_ref: str,
		event_type: str, record_type: str, record_id: str, occurred_at: str,
	) -> None:
		connection.execute("""INSERT INTO recommendation_audit_events (
			tenant_id, actor_ref, event_type, record_type, record_id, occurred_at
		) VALUES (?, ?, ?, ?, ?, ?)""",
		(tenant_id, actor_ref, event_type, record_type, record_id, occurred_at))

	def create(
		self, tenant_id: str, record_type: str, record_id: str, owner_ref: str | None,
		data: dict[str, Any], *, actor_ref: str, retain_history: bool = False,
		expires_at: datetime | None = None,
	) -> dict[str, Any]:
		self._validate_scope(tenant_id, record_type, record_id, actor_ref)
		if owner_ref is not None and (not isinstance(owner_ref, str) or not owner_ref.strip()):
			raise ValueError("owner_ref must be a non-empty string when provided")
		serialized = self._validate_data(data)
		now = self._timestamp()
		expiry = self._timestamp(expires_at) if expires_at is not None else None
		try:
			with self._connect() as connection:
				connection.execute("BEGIN IMMEDIATE")
				connection.execute("""INSERT INTO recommendation_records (
					tenant_id, record_type, record_id, owner_ref, record_version,
					created_at, updated_at, expires_at, data_json
				) VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?)""",
				(tenant_id, record_type, record_id, owner_ref, now, now, expiry, serialized))
				self._audit(connection, tenant_id, actor_ref, "created", record_type, record_id, now)
				if retain_history:
					connection.execute("""INSERT INTO recommendation_record_history (
						tenant_id, record_type, record_id, record_version, recorded_at, data_json
					) VALUES (?, ?, ?, 1, ?, ?)""",
					(tenant_id, record_type, record_id, now, serialized))
		except sqlite3.IntegrityError as error:
			raise ValueError(f"Duplicate {record_type} record_id: {record_id}") from error
		return self.get(tenant_id, record_type, record_id) or {}

	def get(
		self, tenant_id: str, record_type: str, record_id: str, *,
		owner_ref: str | None = None,
	) -> dict[str, Any] | None:
		query = """SELECT * FROM recommendation_records
			WHERE tenant_id = ? AND record_type = ? AND record_id = ?
			AND (expires_at IS NULL OR expires_at > ?)"""
		values: list[Any] = [tenant_id, record_type, record_id, self._timestamp()]
		if owner_ref is not None:
			query += " AND owner_ref = ?"
			values.append(owner_ref)
		with self._connect() as connection:
			row = connection.execute(query, values).fetchone()
		return self._deserialize(row) if row else None

	def list(
		self, tenant_id: str, record_type: str, *, owner_ref: str | None = None,
		include_all_owners: bool = False, limit: int = 100,
	) -> tuple[dict[str, Any], ...]:
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
			raise ValueError("limit must be between 1 and 500")
		query = """SELECT * FROM recommendation_records
			WHERE tenant_id = ? AND record_type = ? AND (expires_at IS NULL OR expires_at > ?)"""
		values: list[Any] = [tenant_id, record_type, self._timestamp()]
		if owner_ref is not None:
			query += " AND owner_ref = ?"
			values.append(owner_ref)
		elif not include_all_owners:
			query += " AND owner_ref IS NULL"
		query += " ORDER BY updated_at DESC, record_id LIMIT ?"
		values.append(limit)
		with self._connect() as connection:
			rows = connection.execute(query, values).fetchall()
		return tuple(self._deserialize(row) for row in rows)

	def update(
		self, tenant_id: str, record_type: str, record_id: str, data: dict[str, Any], *,
		expected_version: int, actor_ref: str, owner_ref: str | None = None,
		retain_history: bool = False, expires_at: datetime | None = None,
	) -> dict[str, Any]:
		self._validate_scope(tenant_id, record_type, record_id, actor_ref)
		if not isinstance(expected_version, int) or isinstance(expected_version, bool) or expected_version < 1:
			raise ValueError("expected_version must be a positive integer")
		if owner_ref is not None and (not isinstance(owner_ref, str) or not owner_ref.strip()):
			raise ValueError("owner_ref must be a non-empty string when provided")
		serialized = self._validate_data(data)
		now = self._timestamp()
		expiry = self._timestamp(expires_at) if expires_at is not None else None
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			query = """SELECT * FROM recommendation_records
				WHERE tenant_id = ? AND record_type = ? AND record_id = ?"""
			values: list[Any] = [tenant_id, record_type, record_id]
			if owner_ref is not None:
				query += " AND owner_ref = ?"
				values.append(owner_ref)
			row = connection.execute(query, values).fetchone()
			if row is None:
				raise ValueError(f"Unknown {record_type} record_id: {record_id}")
			if row["record_version"] != expected_version:
				raise ValueError("Record version conflict; reload before updating")
			next_version = expected_version + 1
			if retain_history:
				connection.execute("""INSERT OR IGNORE INTO recommendation_record_history (
					tenant_id, record_type, record_id, record_version, recorded_at, data_json
				) VALUES (?, ?, ?, ?, ?, ?)""",
				(tenant_id, record_type, record_id, expected_version, now, row["data_json"]))
				connection.execute("""INSERT INTO recommendation_record_history (
					tenant_id, record_type, record_id, record_version, recorded_at, data_json
				) VALUES (?, ?, ?, ?, ?, ?)""",
				(tenant_id, record_type, record_id, next_version, now, serialized))
			connection.execute("""UPDATE recommendation_records
				SET record_version = ?, updated_at = ?, expires_at = ?, data_json = ?
				WHERE tenant_id = ? AND record_type = ? AND record_id = ?""",
				(next_version, now, expiry, serialized, tenant_id, record_type, record_id))
			self._audit(connection, tenant_id, actor_ref, "updated", record_type, record_id, now)
		return self.get(tenant_id, record_type, record_id, owner_ref=owner_ref) or {}

	def delete(
		self, tenant_id: str, record_type: str, record_id: str, *,
		actor_ref: str, owner_ref: str | None = None,
	) -> bool:
		self._validate_scope(tenant_id, record_type, record_id, actor_ref)
		now = self._timestamp()
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			query = """DELETE FROM recommendation_records
				WHERE tenant_id = ? AND record_type = ? AND record_id = ?"""
			values: list[Any] = [tenant_id, record_type, record_id]
			if owner_ref is not None:
				query += " AND owner_ref = ?"
				values.append(owner_ref)
			cursor = connection.execute(query, values)
			if cursor.rowcount:
				connection.execute("""DELETE FROM recommendation_record_history
					WHERE tenant_id = ? AND record_type = ? AND record_id = ?""",
				(tenant_id, record_type, record_id))
				self._audit(connection, tenant_id, actor_ref, "deleted", record_type, record_id, now)
		return cursor.rowcount > 0

	def audit_events(self, tenant_id: str, *, limit: int = 100) -> tuple[dict[str, Any], ...]:
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
			raise ValueError("limit must be between 1 and 500")
		with self._connect() as connection:
			rows = connection.execute("""SELECT actor_ref, event_type, record_type, record_id, occurred_at
				FROM recommendation_audit_events WHERE tenant_id = ?
				ORDER BY event_id DESC LIMIT ?""", (tenant_id, limit)).fetchall()
		return tuple(dict(row) for row in rows)

	def purge_expired(
		self, now: datetime | None = None, *, tenant_id: str | None = None,
	) -> int:
		timestamp = self._timestamp(now)
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			query = """SELECT tenant_id, record_type, record_id
				FROM recommendation_records WHERE expires_at IS NOT NULL AND expires_at <= ?"""
			values: list[Any] = [timestamp]
			if tenant_id is not None:
				query += " AND tenant_id = ?"
				values.append(tenant_id)
			rows = connection.execute(query, values).fetchall()
			for row in rows:
				connection.execute("""DELETE FROM recommendation_record_history
					WHERE tenant_id = ? AND record_type = ? AND record_id = ?""",
				(row["tenant_id"], row["record_type"], row["record_id"]))
				self._audit(
					connection, row["tenant_id"], "system:retention", "expired",
					row["record_type"], row["record_id"], timestamp,
				)
			delete_query = "DELETE FROM recommendation_records WHERE expires_at IS NOT NULL AND expires_at <= ?"
			delete_values: list[Any] = [timestamp]
			if tenant_id is not None:
				delete_query += " AND tenant_id = ?"
				delete_values.append(tenant_id)
			connection.execute(delete_query, delete_values)
		return len(rows)

	def join_support_group(
		self, tenant_id: str, membership_id: str, subject_ref: str,
		expected_version: int, actor_ref: str,
	) -> dict[str, Any]:
		self._validate_scope(tenant_id, "group_membership", membership_id, actor_ref)
		if not subject_ref.strip():
			raise ValueError("subject_ref is required")
		now = self._timestamp()
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			member_row = connection.execute("""SELECT * FROM recommendation_records
				WHERE tenant_id = ? AND record_type = 'group_membership'
				AND record_id = ? AND owner_ref = ? AND (expires_at IS NULL OR expires_at > ?)""",
				(tenant_id, membership_id, subject_ref, now)).fetchone()
			if member_row is None:
				raise ValueError("Group membership not found")
			if member_row["record_version"] != expected_version:
				raise ValueError("Record version conflict; reload before updating")
			membership = json.loads(member_row["data_json"])
			if membership.get("status") != "approved":
				raise ValueError("Only approved membership requests can be joined")
			group_row = connection.execute("""SELECT data_json FROM recommendation_records
				WHERE tenant_id = ? AND record_type = 'support_group' AND record_id = ?""",
				(tenant_id, membership.get("group_id"))).fetchone()
			if group_row is None:
				raise ValueError("Support group not found")
			group = json.loads(group_row["data_json"])
			if group.get("status") != "active" or group.get("availability_status") != "available":
				raise PermissionError("Group is not accepting members")
			age = membership.get("age_at_request")
			if not isinstance(age, int) or not group.get("minimum_age", 0) <= age <= group.get("maximum_age", 120):
				raise PermissionError("Membership age is outside the group's current eligibility")
			rows = connection.execute("""SELECT data_json FROM recommendation_records
				WHERE tenant_id = ? AND record_type = 'group_membership'
				AND (expires_at IS NULL OR expires_at > ?)""", (tenant_id, now)).fetchall()
			active_count = sum(
				1 for row in rows
				if (record := json.loads(row["data_json"])).get("group_id") == group["group_id"]
				and record.get("status") in {"approved", "joined"}
			)
			if group.get("capacity") is not None and active_count > group["capacity"]:
				raise PermissionError("Group capacity has been reached")
			membership["status"] = "joined"
			membership["status_changed_at"] = now
			connection.execute("""UPDATE recommendation_records
				SET record_version = record_version + 1, updated_at = ?, data_json = ?
				WHERE tenant_id = ? AND record_type = 'group_membership' AND record_id = ?
				AND owner_ref = ? AND record_version = ?""",
				(now, json.dumps(membership, sort_keys=True, ensure_ascii=False, allow_nan=False),
				 tenant_id, membership_id, subject_ref, expected_version))
			self._audit(connection, tenant_id, actor_ref, "joined", "group_membership", membership_id, now)
			row = connection.execute("""SELECT * FROM recommendation_records
				WHERE tenant_id = ? AND record_type = 'group_membership' AND record_id = ?""",
				(tenant_id, membership_id)).fetchone()
		return self._deserialize(row)

	def delete_subject(self, tenant_id: str, subject_ref: str, *, actor_ref: str) -> int:
		self._validate_scope(tenant_id, "subject", subject_ref, actor_ref)
		now = self._timestamp()
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			rows = connection.execute("""SELECT record_type, record_id
				FROM recommendation_records WHERE tenant_id = ? AND owner_ref = ?""",
				(tenant_id, subject_ref)).fetchall()
			for row in rows:
				connection.execute("""DELETE FROM recommendation_record_history
					WHERE tenant_id = ? AND record_type = ? AND record_id = ?""",
					(tenant_id, row["record_type"], row["record_id"]))
				self._audit(
					connection, tenant_id, actor_ref, "subject_erased",
					row["record_type"], row["record_id"], now,
				)
			connection.execute(
				"DELETE FROM recommendation_records WHERE tenant_id = ? AND owner_ref = ?",
				(tenant_id, subject_ref),
			)
		return len(rows)

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		with self._connect() as connection:
			row = connection.execute("""
				SELECT EXISTS (
					SELECT 1 FROM recommendation_records
					WHERE tenant_id = ? AND owner_ref = ?
					UNION ALL
					SELECT 1 FROM recommendation_record_history
					WHERE tenant_id = ? AND owner_ref = ?
				)
			""", (tenant_id, subject_ref, tenant_id, subject_ref)).fetchone()
		return bool(row[0])
