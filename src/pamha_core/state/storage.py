from __future__ import annotations

import sqlite3
from datetime import datetime
from pathlib import Path

from ..storage_security import require_local_sqlite
from . import (
	EvidenceClass,
	RetractionReason,
	StateObservation,
	StateRetraction,
)


class SQLiteStateRepository:
	"""Durable, tenant-scoped local storage for minimized longitudinal events."""

	def __init__(self, path: Path):
		require_local_sqlite("PAMHA_ENVIRONMENT")
		self.path = path.resolve()
		self.path.parent.mkdir(parents=True, exist_ok=True)
		with self._connect() as connection:
			connection.execute("""CREATE TABLE IF NOT EXISTS state_observations (
				tenant_id TEXT NOT NULL,
				subject_ref TEXT NOT NULL,
				observation_id TEXT NOT NULL,
				key TEXT NOT NULL,
				value_code TEXT NOT NULL,
				evidence_class TEXT NOT NULL,
				source_ref TEXT NOT NULL,
				observed_at TEXT NOT NULL,
				recorded_at TEXT NOT NULL,
				consent_ref TEXT NOT NULL,
				methodology_version TEXT NOT NULL,
				confidence REAL,
				confidence_method TEXT,
				purpose TEXT NOT NULL,
				recorded_by TEXT,
				expires_at TEXT,
				PRIMARY KEY (tenant_id, subject_ref, observation_id),
				UNIQUE (tenant_id, subject_ref, observation_id, consent_ref)
			)""")
			connection.execute("""CREATE INDEX IF NOT EXISTS state_observation_history_idx
				ON state_observations(tenant_id, subject_ref, observed_at, recorded_at)""")
			observation_columns = {
				row["name"] for row in connection.execute("PRAGMA table_info(state_observations)")
			}
			if "recorded_by" not in observation_columns:
				connection.execute("ALTER TABLE state_observations ADD COLUMN recorded_by TEXT")
			if "expires_at" not in observation_columns:
				connection.execute("ALTER TABLE state_observations ADD COLUMN expires_at TEXT")
			connection.execute("""CREATE TABLE IF NOT EXISTS state_retractions (
				tenant_id TEXT NOT NULL,
				subject_ref TEXT NOT NULL,
				event_id TEXT NOT NULL,
				observation_id TEXT NOT NULL,
				consent_ref TEXT NOT NULL,
				reason TEXT NOT NULL,
				retracted_at TEXT NOT NULL,
				retracted_by TEXT,
				PRIMARY KEY (tenant_id, event_id),
				UNIQUE (tenant_id, subject_ref, observation_id),
				FOREIGN KEY (tenant_id, subject_ref, observation_id, consent_ref)
					REFERENCES state_observations
					(tenant_id, subject_ref, observation_id, consent_ref)
					ON DELETE CASCADE
			)""")
			connection.execute("""CREATE INDEX IF NOT EXISTS state_retraction_subject_idx
				ON state_retractions(tenant_id, subject_ref, retracted_at)""")
			retraction_columns = {
				row["name"] for row in connection.execute("PRAGMA table_info(state_retractions)")
			}
			if "retracted_by" not in retraction_columns:
				connection.execute("ALTER TABLE state_retractions ADD COLUMN retracted_by TEXT")

	def _connect(self) -> sqlite3.Connection:
		connection = sqlite3.connect(self.path, timeout=5)
		connection.row_factory = sqlite3.Row
		connection.execute("PRAGMA foreign_keys = ON")
		return connection

	def add_observation(self, observation: StateObservation) -> None:
		with self._connect() as connection:
			row = connection.execute("""SELECT * FROM state_observations
				WHERE tenant_id = ? AND subject_ref = ? AND observation_id = ?""", (
				observation.tenant_id, observation.subject_ref, observation.observation_id,
			)).fetchone()
			if row is not None:
				if _observation_from_row(row) != observation:
					raise ValueError("observation_id already exists with different content")
				return
			connection.execute("""INSERT INTO state_observations (
				tenant_id, subject_ref, observation_id, key, value_code, evidence_class,
				source_ref, observed_at, recorded_at, consent_ref, methodology_version,
				confidence, confidence_method, purpose, recorded_by, expires_at
			) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""", (
				observation.tenant_id,
				observation.subject_ref,
				observation.observation_id,
				observation.key,
				observation.value_code,
				observation.evidence_class.value,
				observation.source_ref,
				observation.observed_at.isoformat(),
				observation.recorded_at.isoformat(),
				observation.consent_ref,
				observation.methodology_version,
				observation.confidence,
				observation.confidence_method,
				observation.purpose,
				observation.recorded_by,
				observation.expires_at.isoformat() if observation.expires_at is not None else None,
			))

	def observation(
		self, tenant_id: str, subject_ref: str, observation_id: str,
	) -> StateObservation | None:
		with self._connect() as connection:
			row = connection.execute("""SELECT * FROM state_observations
				WHERE tenant_id = ? AND subject_ref = ? AND observation_id = ?""",
				(tenant_id, subject_ref, observation_id)).fetchone()
		return _observation_from_row(row) if row is not None else None

	def observations(self, tenant_id: str, subject_ref: str) -> tuple[StateObservation, ...]:
		with self._connect() as connection:
			rows = connection.execute("""SELECT * FROM state_observations
				WHERE tenant_id = ? AND subject_ref = ?
				ORDER BY observed_at, recorded_at, observation_id""",
				(tenant_id, subject_ref)).fetchall()
		return tuple(_observation_from_row(row) for row in rows)

	def add_retraction(self, event: StateRetraction) -> None:
		with self._connect() as connection:
			observation = connection.execute("""SELECT 1 FROM state_observations
				WHERE tenant_id = ? AND subject_ref = ? AND observation_id = ?
				AND consent_ref = ?""", (
				event.tenant_id, event.subject_ref, event.observation_id, event.consent_ref,
			)).fetchone()
			if observation is None:
				raise ValueError("Retraction must reference an observation under the same consent")
			duplicate = connection.execute("""SELECT 1 FROM state_retractions
				WHERE tenant_id = ? AND subject_ref = ? AND observation_id = ?""", (
				event.tenant_id, event.subject_ref, event.observation_id,
			)).fetchone()
			if duplicate is not None:
				raise ValueError("Observation has already been retracted")
			try:
				connection.execute("""INSERT INTO state_retractions (
					tenant_id, subject_ref, event_id, observation_id, consent_ref,
					reason, retracted_at, retracted_by
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (
					event.tenant_id,
					event.subject_ref,
					event.event_id,
					event.observation_id,
					event.consent_ref,
					event.reason.value,
					event.retracted_at.isoformat(),
					event.retracted_by,
				))
			except sqlite3.IntegrityError as error:
				raise ValueError("Retraction event_id must be unique within the tenant") from error

	def retractions(self, tenant_id: str, subject_ref: str) -> tuple[StateRetraction, ...]:
		with self._connect() as connection:
			rows = connection.execute("""SELECT * FROM state_retractions
				WHERE tenant_id = ? AND subject_ref = ?
				ORDER BY retracted_at, event_id""", (tenant_id, subject_ref)).fetchall()
		return tuple(_retraction_from_row(row) for row in rows)

	def delete_subject(self, tenant_id: str, subject_ref: str) -> int:
		with self._connect() as connection:
			observation_count = connection.execute("""SELECT COUNT(*) FROM state_observations
				WHERE tenant_id = ? AND subject_ref = ?""",
				(tenant_id, subject_ref)).fetchone()[0]
			retraction_count = connection.execute("""SELECT COUNT(*) FROM state_retractions
				WHERE tenant_id = ? AND subject_ref = ?""",
				(tenant_id, subject_ref)).fetchone()[0]
			connection.execute("""DELETE FROM state_observations
				WHERE tenant_id = ? AND subject_ref = ?""", (tenant_id, subject_ref))
		return int(observation_count + retraction_count)

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		with self._connect() as connection:
			observation = connection.execute("""SELECT EXISTS (
				SELECT 1 FROM state_observations
				WHERE tenant_id = ? AND subject_ref = ?
			)""", (tenant_id, subject_ref)).fetchone()[0]
			retraction = connection.execute("""SELECT EXISTS (
				SELECT 1 FROM state_retractions
				WHERE tenant_id = ? AND subject_ref = ?
			)""", (tenant_id, subject_ref)).fetchone()[0]
		return bool(observation or retraction)

	def purge_expired(self, now: datetime | None = None, *, tenant_id: str | None = None) -> int:
		cutoff = (now or datetime.now()).isoformat()
		query = "DELETE FROM state_observations WHERE expires_at IS NOT NULL AND expires_at <= ?"
		parameters: list[object] = [cutoff]
		if tenant_id is not None:
			query += " AND tenant_id = ?"
			parameters.append(tenant_id)
		with self._connect() as connection:
			cursor = connection.execute(query, parameters)
		return cursor.rowcount


def _observation_from_row(row: sqlite3.Row) -> StateObservation:
	return StateObservation(
		observation_id=row["observation_id"],
		tenant_id=row["tenant_id"],
		subject_ref=row["subject_ref"],
		key=row["key"],
		value_code=row["value_code"],
		evidence_class=EvidenceClass(row["evidence_class"]),
		source_ref=row["source_ref"],
		observed_at=datetime.fromisoformat(row["observed_at"]),
		recorded_at=datetime.fromisoformat(row["recorded_at"]),
		consent_ref=row["consent_ref"],
		methodology_version=row["methodology_version"],
		confidence=row["confidence"],
		confidence_method=row["confidence_method"],
		purpose=row["purpose"],
		recorded_by=row["recorded_by"],
		expires_at=datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None,
	)


def _retraction_from_row(row: sqlite3.Row) -> StateRetraction:
	return StateRetraction(
		event_id=row["event_id"],
		tenant_id=row["tenant_id"],
		subject_ref=row["subject_ref"],
		observation_id=row["observation_id"],
		consent_ref=row["consent_ref"],
		reason=RetractionReason(row["reason"]),
		retracted_at=datetime.fromisoformat(row["retracted_at"]),
		retracted_by=row["retracted_by"],
	)


__all__ = ["SQLiteStateRepository"]
