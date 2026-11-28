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
		self.add_observations((observation,))

	def add_observations(self, observations: tuple[StateObservation, ...]) -> None:
		if (
			not observations or len(observations) > 100
			or any(not isinstance(item, StateObservation) for item in observations)
		):
			raise ValueError("observations must contain between 1 and 100 StateObservation values")
		identity = (
			observations[0].tenant_id,
			observations[0].subject_ref,
			observations[0].consent_ref,
		)
		if any(
			(item.tenant_id, item.subject_ref, item.consent_ref) != identity
			for item in observations
		):
			raise ValueError("A batch must share tenant, subject, and consent")
		unique: dict[tuple[str, str, str], StateObservation] = {}
		for observation in observations:
			key = (observation.tenant_id, observation.subject_ref, observation.observation_id)
			if key in unique and unique[key] != observation:
				raise ValueError("observation_id is duplicated with different content")
			unique[key] = observation
		tenant_id, subject_ref = observations[0].tenant_id, observations[0].subject_ref
		if any(item.tenant_id != tenant_id or item.subject_ref != subject_ref for item in observations):
			raise ValueError("A batch must share tenant and subject")
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				for consent_ref in sorted({item.consent_ref for item in unique.values()}):
					connection.execute(
						"SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
						(tenant_id, f"{subject_ref}:{consent_ref}"),
					)
				for observation in unique.values():
					revoked = connection.execute("""
						SELECT 1 FROM pamha.state_consent_tombstones
						WHERE tenant_id = %s AND subject_ref = %s AND consent_ref = %s
					""", (
						tenant_id, subject_ref, observation.consent_ref,
					)).fetchone()
					if revoked is not None:
						raise PermissionError("Consent has been revoked for this subject")
					existing_row = connection.execute("""
						SELECT * FROM pamha.state_observations
						WHERE tenant_id = %s AND subject_ref = %s AND observation_id = %s
						FOR UPDATE
					""", (
						tenant_id, subject_ref, observation.observation_id,
					)).fetchone()
					if existing_row is not None:
						if self._observation(existing_row) != observation:
							raise ValueError("observation_id already exists with different content")
						continue
					cursor = connection.execute("""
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
					if cursor.rowcount == 0:
						existing_row = connection.execute("""
							SELECT * FROM pamha.state_observations
							WHERE tenant_id = %s AND subject_ref = %s AND observation_id = %s
						""", (
							tenant_id, subject_ref, observation.observation_id,
						)).fetchone()
						if existing_row is None or self._observation(existing_row) != observation:
							raise ValueError("observation_id already exists with different content")
					else:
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

	def observation(
		self, tenant_id: str, subject_ref: str, observation_id: str,
	) -> StateObservation | None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT * FROM pamha.state_observations
				WHERE tenant_id = %s AND subject_ref = %s AND observation_id = %s
			""", (tenant_id, subject_ref, observation_id)).fetchone()
		return self._observation(row) if row else None

	def observations(
		self, tenant_id: str, subject_ref: str, *,
		since: datetime | None = None, until: datetime | None = None,
		limit: int | None = None, consent_ref: str | None = None,
	) -> tuple[StateObservation, ...]:
		query = """
			SELECT * FROM pamha.state_observations
			WHERE tenant_id = %s AND subject_ref = %s
		"""
		parameters: list[Any] = [tenant_id, subject_ref]
		if since is not None:
			query += " AND observed_at >= %s"
			parameters.append(since)
		if until is not None:
			query += " AND observed_at <= %s"
			parameters.append(until)
		if consent_ref is not None:
			query += " AND consent_ref = %s"
			parameters.append(consent_ref)
		if limit is not None:
			if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
				raise ValueError("limit must be a positive integer")
			query += " ORDER BY observed_at DESC, recorded_at DESC, observation_id DESC LIMIT %s"
			parameters.append(limit)
		else:
			query += " ORDER BY observed_at, recorded_at, observation_id"
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute(query, parameters).fetchall()
		return tuple(sorted(
			(self._observation(row) for row in rows),
			key=lambda item: (item.observed_at, item.recorded_at, item.observation_id),
		))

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

	def retractions(
		self, tenant_id: str, subject_ref: str, *,
		consent_ref: str | None = None, since: datetime | None = None,
		until: datetime | None = None, limit: int | None = None,
		retracted_until: datetime | None = None,
	) -> tuple[StateRetraction, ...]:
		selected = """
			SELECT observation_id FROM pamha.state_observations
			WHERE tenant_id = %s AND subject_ref = %s
		"""
		selected_parameters: list[Any] = [tenant_id, subject_ref]
		if consent_ref is not None:
			selected += " AND consent_ref = %s"
			selected_parameters.append(consent_ref)
		if since is not None:
			selected += " AND observed_at >= %s"
			selected_parameters.append(since)
		if until is not None:
			selected += " AND observed_at <= %s"
			selected_parameters.append(until)
		selected += " ORDER BY observed_at DESC, recorded_at DESC, observation_id DESC"
		if limit is not None:
			if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
				raise ValueError("limit must be a positive integer")
			selected += " LIMIT %s"
			selected_parameters.append(limit)
		query = f"""
			SELECT r.* FROM pamha.state_retractions r
			JOIN ({selected}) selected
				ON selected.observation_id = r.observation_id
			WHERE r.tenant_id = %s AND r.subject_ref = %s
		"""
		parameters = selected_parameters + [tenant_id, subject_ref]
		if consent_ref is not None:
			query += " AND r.consent_ref = %s"
			parameters.append(consent_ref)
		if retracted_until is not None:
			query += " AND r.retracted_at <= %s"
			parameters.append(retracted_until)
		query += " ORDER BY r.retracted_at, r.event_id"
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute(query, parameters).fetchall()
		return tuple(self._retraction(row) for row in rows)

	def revoke_consent(
		self, tenant_id: str, subject_ref: str, consent_ref: str, *,
		revoked_by: str | None = None,
	) -> int:
		now = datetime.now(timezone.utc)
		with self.database.connection_for_tenant(tenant_id) as connection:
			with connection.transaction():
				connection.execute(
					"SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))",
					(tenant_id, f"{subject_ref}:{consent_ref}"),
				)
				retraction_count = connection.execute("""
					SELECT COUNT(*) AS count FROM pamha.state_retractions
					WHERE tenant_id = %s AND subject_ref = %s AND consent_ref = %s
				""", (tenant_id, subject_ref, consent_ref)).fetchone()["count"]
				rows = connection.execute("""
					DELETE FROM pamha.state_observations
					WHERE tenant_id = %s AND subject_ref = %s AND consent_ref = %s
					RETURNING observation_id
				""", (tenant_id, subject_ref, consent_ref)).fetchall()
				connection.execute("""
					INSERT INTO pamha.state_consent_tombstones
						(tenant_id, subject_ref, consent_ref, revoked_at, revoked_by)
					VALUES (%s, %s, %s, %s, %s)
					ON CONFLICT (tenant_id, subject_ref, consent_ref) DO NOTHING
				""", (
					tenant_id, subject_ref, consent_ref, now,
					revoked_by or "system:unknown",
				))
				connection.execute("""
					INSERT INTO pamha.state_audit_events
						(tenant_id, actor_ref, event_type, record_id, occurred_at)
					VALUES (%s, %s, 'consent_revoked', %s, %s)
				""", (
					tenant_id,
					revoked_by or "system:unknown",
					f"{subject_ref}:{consent_ref}",
					now,
				))
		return len(rows) + retraction_count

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
