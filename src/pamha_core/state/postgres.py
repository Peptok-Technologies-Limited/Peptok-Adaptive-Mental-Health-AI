from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from psycopg import errors

from ..data.postgres import PostgresDatabase
from . import (
	EvidenceClass,
	RetractionReason,
	StateObservation,
	StateRetraction,
)


class PostgresStateRepository:
	"""Tenant-RLS PostgreSQL repository for longitudinal observations and retractions."""

	def __init__(self, database: PostgresDatabase):
		self.database = database

	def add_observation(self, observation: StateObservation) -> None:
		with self.database.connection_for_tenant(observation.tenant_id) as connection:
			try:
				connection.execute("""
					INSERT INTO pamha.state_observations (
						tenant_id, subject_ref, observation_id, key, value_code,
						evidence_class, source_ref, observed_at, recorded_at,
						consent_ref, methodology_version, confidence,
						confidence_method, purpose, recorded_by, expires_at
					) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
					ON CONFLICT (tenant_id, subject_ref, observation_id) DO NOTHING
				""", (
					observation.tenant_id, observation.subject_ref,
					observation.observation_id, observation.key, observation.value_code,
					observation.evidence_class.value, observation.source_ref,
					observation.observed_at, observation.recorded_at,
					observation.consent_ref, observation.methodology_version,
					observation.confidence, observation.confidence_method,
					observation.purpose, observation.recorded_by, observation.expires_at,
				))
				connection.execute("""
					INSERT INTO pamha.state_audit_events
						(tenant_id, actor_ref, event_type, record_id, occurred_at)
					VALUES (%s, %s, 'observation_recorded', %s, %s)
				""", (
					observation.tenant_id,
					observation.recorded_by or "system:unknown",
					observation.observation_id,
					observation.recorded_at,
				))
			except errors.UniqueViolation as exc:
				raise ValueError("observation_id already exists") from exc
		existing = self.observation(
			observation.tenant_id, observation.subject_ref, observation.observation_id,
		)
		if existing is not None and existing != observation:
			raise ValueError("observation_id already exists with different content")

	def observation(
		self, tenant_id: str, subject_ref: str, observation_id: str,
	) -> StateObservation | None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT * FROM pamha.state_observations
				WHERE tenant_id = %s AND subject_ref = %s AND observation_id = %s
			""", (tenant_id, subject_ref, observation_id)).fetchone()
		return self._observation(row) if row else None

	def observations(self, tenant_id: str, subject_ref: str) -> tuple[StateObservation, ...]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute("""
				SELECT * FROM pamha.state_observations
				WHERE tenant_id = %s AND subject_ref = %s
				ORDER BY observed_at, recorded_at, observation_id
			""", (tenant_id, subject_ref)).fetchall()
		return tuple(self._observation(row) for row in rows)

	def add_retraction(self, event: StateRetraction) -> None:
		with self.database.connection_for_tenant(event.tenant_id) as connection:
			try:
				cursor = connection.execute("""
					INSERT INTO pamha.state_retractions (
						tenant_id, subject_ref, event_id, observation_id,
						consent_ref, reason, retracted_at, retracted_by
					) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
				""", (
					event.tenant_id, event.subject_ref, event.event_id,
					event.observation_id, event.consent_ref, event.reason.value,
					event.retracted_at, event.retracted_by,
				))
				connection.execute("""
					INSERT INTO pamha.state_audit_events
						(tenant_id, actor_ref, event_type, record_id, occurred_at)
					VALUES (%s, %s, 'observation_retracted', %s, %s)
				""", (
					event.tenant_id,
					event.retracted_by or "system:unknown",
					event.event_id,
					event.retracted_at,
				))
			except errors.UniqueViolation as exc:
				raise ValueError("Retraction event_id must be unique or observation already retracted") from exc

	def retractions(self, tenant_id: str, subject_ref: str) -> tuple[StateRetraction, ...]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute("""
				SELECT * FROM pamha.state_retractions
				WHERE tenant_id = %s AND subject_ref = %s
				ORDER BY retracted_at, event_id
			""", (tenant_id, subject_ref)).fetchall()
		return tuple(self._retraction(row) for row in rows)

	def delete_subject(self, tenant_id: str, subject_ref: str) -> int:
		with self.database.connection_for_tenant(tenant_id) as connection:
			retractions = connection.execute("""
				DELETE FROM pamha.state_retractions
				WHERE tenant_id = %s AND subject_ref = %s
				RETURNING 1
			""", (tenant_id, subject_ref)).fetchall()
			observations = connection.execute("""
				DELETE FROM pamha.state_observations
				WHERE tenant_id = %s AND subject_ref = %s
				RETURNING 1
			""", (tenant_id, subject_ref)).fetchall()
		return len(retractions) + len(observations)

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT
					EXISTS (SELECT 1 FROM pamha.state_observations WHERE tenant_id = %s AND subject_ref = %s)
					OR EXISTS (SELECT 1 FROM pamha.state_retractions WHERE tenant_id = %s AND subject_ref = %s)
					AS present
			""", (tenant_id, subject_ref, tenant_id, subject_ref)).fetchone()
		return row["present"] is True

	def purge_expired(
		self, now: datetime | None = None, *, tenant_id: str | None = None,
	) -> int:
		cutoff = now or datetime.now(timezone.utc)
		if cutoff.tzinfo is None or cutoff.utcoffset() is None:
			raise ValueError("now must include a timezone")
		if not tenant_id:
			raise ValueError("tenant_id is required for tenant-role PostgreSQL")
		with self.database.connection_for_tenant(tenant_id) as connection:
			cursor = connection.execute("""
				DELETE FROM pamha.state_observations
				WHERE tenant_id = %s AND expires_at IS NOT NULL AND expires_at <= %s
			""", (tenant_id, cutoff))
		return cursor.rowcount

	@staticmethod
	def _observation(row: dict[str, Any]) -> StateObservation:
		return StateObservation(
			observation_id=row["observation_id"],
			tenant_id=row["tenant_id"],
			subject_ref=row["subject_ref"],
			key=row["key"],
			value_code=row["value_code"],
			evidence_class=EvidenceClass(row["evidence_class"]),
			source_ref=row["source_ref"],
			observed_at=row["observed_at"],
			recorded_at=row["recorded_at"],
			consent_ref=row["consent_ref"],
			methodology_version=row["methodology_version"],
			confidence=row["confidence"],
			confidence_method=row["confidence_method"],
			purpose=row["purpose"],
			recorded_by=row["recorded_by"],
			expires_at=row["expires_at"],
		)

	@staticmethod
	def _retraction(row: dict[str, Any]) -> StateRetraction:
		return StateRetraction(
			event_id=row["event_id"],
			tenant_id=row["tenant_id"],
			subject_ref=row["subject_ref"],
			observation_id=row["observation_id"],
			consent_ref=row["consent_ref"],
			reason=RetractionReason(row["reason"]),
			retracted_at=row["retracted_at"],
			retracted_by=row["retracted_by"],
		)


__all__ = ["PostgresStateRepository"]
