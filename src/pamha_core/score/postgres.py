from __future__ import annotations

from datetime import datetime

from psycopg.types.json import Jsonb

from ..data.postgres import PostgresDatabase
from .contracts import WellbeingScoreResult
from .storage import _deserialize, _serialize


class PostgresScoreRepository:
	"""ScoreRepository backed by tenant-role PostgreSQL and RLS."""

	def __init__(self, database: PostgresDatabase):
		self.database = database

	def save(self, tenant_id: str, result: WellbeingScoreResult) -> None:
		if not tenant_id.strip() or result.score_id is None or result.tenant_id != tenant_id:
			raise ValueError("authenticated tenant_id and score_id are required for persisted scores")
		with self.database.connection_for_tenant(tenant_id) as connection:
			connection.execute("""
				INSERT INTO pamha.score_records (
					tenant_id, score_id, subject_ref, period_end, calculated_at, result_json
				) VALUES (%s, %s, %s, %s, %s, %s)
			""", (
				tenant_id, result.score_id, result.subject_ref, result.period_end,
				result.calculated_at, Jsonb(_serialize(result)),
			))

	def latest(
		self, tenant_id: str, subject_ref: str, before: datetime,
	) -> WellbeingScoreResult | None:
		if before.tzinfo is None or before.utcoffset() is None:
			raise ValueError("before must include a timezone")
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT result_json FROM pamha.score_records
				WHERE tenant_id = %s AND subject_ref = %s AND period_end < %s
				ORDER BY period_end DESC, calculated_at DESC LIMIT 1
			""", (tenant_id, subject_ref, before)).fetchone()
		return _deserialize(row["result_json"]) if row else None

	def history(
		self, tenant_id: str, subject_ref: str, limit: int = 100,
	) -> tuple[WellbeingScoreResult, ...]:
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 500:
			raise ValueError("history limit must be between 1 and 500")
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute("""
				SELECT result_json FROM pamha.score_records
				WHERE tenant_id = %s AND subject_ref = %s
				ORDER BY period_end DESC, calculated_at DESC LIMIT %s
			""", (tenant_id, subject_ref, limit)).fetchall()
		return tuple(_deserialize(row["result_json"]) for row in rows)

	def delete_subject(self, tenant_id: str, subject_ref: str) -> int:
		with self.database.connection_for_tenant(tenant_id) as connection:
			cursor = connection.execute("""
				DELETE FROM pamha.score_records
				WHERE tenant_id = %s AND subject_ref = %s
			""", (tenant_id, subject_ref))
		return cursor.rowcount

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT EXISTS (
					SELECT 1 FROM pamha.score_records
					WHERE tenant_id = %s AND subject_ref = %s
				) AS present
			""", (tenant_id, subject_ref)).fetchone()
		return row["present"] is True
