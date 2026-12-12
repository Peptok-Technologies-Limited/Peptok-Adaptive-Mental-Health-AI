from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from ..data.postgres import PostgresDatabase
from ..storage_security import require_local_sqlite
from ..timeouts import connect_sqlite
from .contracts import (
	EmployerInsight,
	EmployerInsightObservation,
	EmployerInsightReport,
	QualitativeState,
	Visualisation,
	VisualisationItem,
)


class EmployerInsightsRepository(Protocol):
	def add_observation(self, tenant_id: str, observation: EmployerInsightObservation) -> None: ...
	def subject_consent_refs(self, tenant_id: str) -> dict[str, tuple[str, ...]]: ...
	def observations_since(
		self, tenant_id: str, since: datetime,
	) -> tuple[EmployerInsightObservation, ...]: ...
	def cached_period(self, tenant_id: str, period_start: datetime) -> EmployerInsightReport | None: ...
	def save_period_if_absent(
		self, tenant_id: str, report: EmployerInsightReport,
	) -> EmployerInsightReport | None: ...
	def is_period_suppressed(self, tenant_id: str, period_start: datetime) -> bool: ...
	def erase_subject(
		self, tenant_id: str, subject_id: str, suppressed_period_start: datetime,
	) -> int: ...


class SQLiteEmployerInsightsRepository:
	"""Local test repository; production deployments use PostgreSQL."""

	def __init__(self, path: Path):
		require_local_sqlite("PAMHA_ENVIRONMENT")
		self.path = path.resolve()
		self.path.parent.mkdir(parents=True, exist_ok=True)
		with self._connect() as connection:
			connection.executescript("""
				CREATE TABLE IF NOT EXISTS employer_insight_observations (
					tenant_id TEXT NOT NULL,
					observation_id TEXT NOT NULL,
					subject_id TEXT NOT NULL,
					consent_ref TEXT NOT NULL,
					observed_at TEXT NOT NULL,
					indicator_code TEXT NOT NULL,
					value REAL NOT NULL,
					age_band TEXT NOT NULL,
					organizational_unit TEXT NOT NULL,
					PRIMARY KEY (tenant_id, observation_id)
				);
				CREATE INDEX IF NOT EXISTS employer_insight_subject_idx
					ON employer_insight_observations(tenant_id, subject_id, observed_at);
				CREATE TABLE IF NOT EXISTS employer_insight_periods (
					tenant_id TEXT NOT NULL,
					period_start TEXT NOT NULL,
					result_json TEXT NOT NULL,
					PRIMARY KEY (tenant_id, period_start)
				);
				CREATE TABLE IF NOT EXISTS employer_insight_suppressions (
					tenant_id TEXT NOT NULL,
					period_start TEXT NOT NULL,
					PRIMARY KEY (tenant_id, period_start)
				);
			""")

	def _connect(self) -> sqlite3.Connection:
		connection = connect_sqlite(self.path, timeout_seconds=5)
		connection.row_factory = sqlite3.Row
		return connection

	def add_observation(self, tenant_id: str, observation: EmployerInsightObservation) -> None:
		with self._connect() as connection:
			connection.execute("""
				INSERT INTO employer_insight_observations (
					tenant_id, observation_id, subject_id, consent_ref, observed_at,
					indicator_code, value, age_band, organizational_unit
				) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
			""", _observation_values(tenant_id, observation))

	def subject_consent_refs(self, tenant_id: str) -> dict[str, tuple[str, ...]]:
		with self._connect() as connection:
			rows = connection.execute("""
				SELECT subject_id, consent_ref
				FROM employer_insight_observations
				WHERE tenant_id = ?
				GROUP BY subject_id, consent_ref
				ORDER BY subject_id, consent_ref
			""", (tenant_id,)).fetchall()
		result: dict[str, list[str]] = {}
		for row in rows:
			result.setdefault(row["subject_id"], []).append(row["consent_ref"])
		return {subject_id: tuple(refs) for subject_id, refs in result.items()}

	def observations_since(
		self, tenant_id: str, since: datetime,
	) -> tuple[EmployerInsightObservation, ...]:
		with self._connect() as connection:
			rows = connection.execute("""
				SELECT observation_id, subject_id, consent_ref, observed_at,
					indicator_code, value, age_band, organizational_unit
				FROM employer_insight_observations
				WHERE tenant_id = ? AND observed_at >= ?
				ORDER BY observed_at, subject_id, observation_id
			""", (tenant_id, since.astimezone(timezone.utc).isoformat())).fetchall()
		return tuple(_observation_from_row(row) for row in rows)

	def cached_period(self, tenant_id: str, period_start: datetime) -> EmployerInsightReport | None:
		with self._connect() as connection:
			row = connection.execute("""
				SELECT result_json FROM employer_insight_periods
				WHERE tenant_id = ? AND period_start = ?
			""", (tenant_id, period_start.astimezone(timezone.utc).isoformat())).fetchone()
		return _deserialize_report(row["result_json"]) if row else None

	def save_period_if_absent(
		self, tenant_id: str, report: EmployerInsightReport,
	) -> EmployerInsightReport | None:
		period_key = report.period_start.astimezone(timezone.utc).isoformat()
		serialized = json.dumps(_serialize_report(report), sort_keys=True, allow_nan=False)
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			suppressed = connection.execute("""
				SELECT 1 FROM employer_insight_suppressions
				WHERE tenant_id = ? AND period_start = ?
			""", (tenant_id, period_key)).fetchone()
			if suppressed:
				connection.rollback()
				return None
			connection.execute("""
				DELETE FROM employer_insight_periods
				WHERE tenant_id = ? AND period_start <> ?
			""", (tenant_id, period_key))
			connection.execute("""
				INSERT OR IGNORE INTO employer_insight_periods
					(tenant_id, period_start, result_json) VALUES (?, ?, ?)
			""", (tenant_id, period_key, serialized))
			row = connection.execute("""
				SELECT result_json FROM employer_insight_periods
				WHERE tenant_id = ? AND period_start = ?
			""", (tenant_id, period_key)).fetchone()
			if row is None:
				raise RuntimeError("Employer insight period was not persisted")
			return _deserialize_report(row["result_json"])

	def is_period_suppressed(self, tenant_id: str, period_start: datetime) -> bool:
		with self._connect() as connection:
			row = connection.execute("""
				SELECT 1 FROM employer_insight_suppressions
				WHERE tenant_id = ? AND period_start = ?
			""", (tenant_id, period_start.astimezone(timezone.utc).isoformat())).fetchone()
		return row is not None

	def erase_subject(
		self, tenant_id: str, subject_id: str, suppressed_period_start: datetime,
	) -> int:
		period_key = suppressed_period_start.astimezone(timezone.utc).isoformat()
		with self._connect() as connection:
			connection.execute("BEGIN IMMEDIATE")
			cursor = connection.execute("""
				DELETE FROM employer_insight_observations
				WHERE tenant_id = ? AND subject_id = ?
			""", (tenant_id, subject_id))
			connection.execute(
				"DELETE FROM employer_insight_periods WHERE tenant_id = ?",
				(tenant_id,),
			)
			connection.execute("""
				INSERT OR IGNORE INTO employer_insight_suppressions
					(tenant_id, period_start) VALUES (?, ?)
			""", (tenant_id, period_key))
			return cursor.rowcount


class PostgresEmployerInsightsRepository:
	"""Tenant-routed durable repository for production employer insight data."""

	def __init__(self, database: PostgresDatabase):
		if not callable(getattr(database, "connection_for_tenant", None)):
			raise TypeError("database must implement connection_for_tenant()")
		self.database = database

	def add_observation(self, tenant_id: str, observation: EmployerInsightObservation) -> None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			connection.execute("""
				INSERT INTO pamha.employer_insight_observations (
					tenant_id, observation_id, subject_id, consent_ref, observed_at,
					indicator_code, value, age_band, organizational_unit
				) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
			""", _observation_values(tenant_id, observation, postgres=True))

	def subject_consent_refs(self, tenant_id: str) -> dict[str, tuple[str, ...]]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute("""
				SELECT subject_id, consent_ref
				FROM pamha.employer_insight_observations
				WHERE tenant_id = %s
				GROUP BY subject_id, consent_ref
				ORDER BY subject_id, consent_ref
			""", (tenant_id,)).fetchall()
		result: dict[str, list[str]] = {}
		for row in rows:
			result.setdefault(row["subject_id"], []).append(row["consent_ref"])
		return {subject_id: tuple(refs) for subject_id, refs in result.items()}

	def observations_since(
		self, tenant_id: str, since: datetime,
	) -> tuple[EmployerInsightObservation, ...]:
		with self.database.connection_for_tenant(tenant_id) as connection:
			rows = connection.execute("""
				SELECT observation_id, subject_id, consent_ref, observed_at,
					indicator_code, value, age_band, organizational_unit
				FROM pamha.employer_insight_observations
				WHERE tenant_id = %s AND observed_at >= %s
				ORDER BY observed_at, subject_id, observation_id
			""", (tenant_id, since.astimezone(timezone.utc))).fetchall()
		return tuple(_observation_from_row(row) for row in rows)

	def cached_period(self, tenant_id: str, period_start: datetime) -> EmployerInsightReport | None:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT result_json FROM pamha.employer_insight_periods
				WHERE tenant_id = %s AND period_start = %s
			""", (tenant_id, period_start.astimezone(timezone.utc))).fetchone()
		return _deserialize_report(row["result_json"]) if row else None

	def save_period_if_absent(
		self, tenant_id: str, report: EmployerInsightReport,
	) -> EmployerInsightReport | None:
		period = report.period_start.astimezone(timezone.utc)
		with self.database.connection_for_tenant(tenant_id) as connection:
			connection.execute(
				"SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
				(tenant_id,),
			)
			connection.execute("""
				DELETE FROM pamha.employer_insight_periods
				WHERE tenant_id = %s AND period_start <> %s
			""", (tenant_id, period))
			connection.execute("""
				INSERT INTO pamha.employer_insight_periods
					(tenant_id, period_start, result_json)
				SELECT %s, %s, %s::jsonb
				WHERE NOT EXISTS (
					SELECT 1 FROM pamha.employer_insight_suppressions
					WHERE tenant_id = %s AND period_start = %s
				)
				ON CONFLICT (tenant_id, period_start) DO NOTHING
			""", (
				tenant_id, period,
				json.dumps(_serialize_report(report), allow_nan=False),
				tenant_id, period,
			))
			row = connection.execute("""
				SELECT result_json FROM pamha.employer_insight_periods
				WHERE tenant_id = %s AND period_start = %s
			""", (tenant_id, period)).fetchone()
		return _deserialize_report(row["result_json"]) if row else None

	def is_period_suppressed(self, tenant_id: str, period_start: datetime) -> bool:
		with self.database.connection_for_tenant(tenant_id) as connection:
			row = connection.execute("""
				SELECT 1 FROM pamha.employer_insight_suppressions
				WHERE tenant_id = %s AND period_start = %s
			""", (tenant_id, period_start.astimezone(timezone.utc),)).fetchone()
		return row is not None

	def erase_subject(
		self, tenant_id: str, subject_id: str, suppressed_period_start: datetime,
	) -> int:
		period = suppressed_period_start.astimezone(timezone.utc)
		with self.database.connection_for_tenant(tenant_id) as connection:
			connection.execute(
				"SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
				(tenant_id,),
			)
			cursor = connection.execute("""
				DELETE FROM pamha.employer_insight_observations
				WHERE tenant_id = %s AND subject_id = %s
			""", (tenant_id, subject_id))
			connection.execute(
				"DELETE FROM pamha.employer_insight_periods WHERE tenant_id = %s",
				(tenant_id,),
			)
			connection.execute("""
				INSERT INTO pamha.employer_insight_suppressions (tenant_id, period_start)
				VALUES (%s, %s) ON CONFLICT (tenant_id, period_start) DO NOTHING
			""", (tenant_id, period))
		return cursor.rowcount


def _observation_values(tenant_id, observation, *, postgres=False):
	observed_at = observation.observed_at.astimezone(timezone.utc)
	return (
		tenant_id,
		observation.observation_id,
		observation.subject_id,
		observation.consent_ref,
		observed_at if postgres else observed_at.isoformat(),
		observation.indicator_code,
		observation.value,
		observation.age_band,
		observation.organizational_unit,
	)


def _observation_from_row(row) -> EmployerInsightObservation:
	observed_at = row["observed_at"]
	if isinstance(observed_at, str):
		observed_at = datetime.fromisoformat(observed_at)
	return EmployerInsightObservation(
		observation_id=row["observation_id"],
		subject_id=row["subject_id"],
		consent_ref=row["consent_ref"],
		observed_at=observed_at.astimezone(timezone.utc),
		indicator_code=row["indicator_code"],
		value=row["value"],
		age_band=row["age_band"],
		organizational_unit=row["organizational_unit"],
	)


def _serialize_report(report: EmployerInsightReport) -> dict:
	return {
		"period_start": report.period_start.isoformat(),
		"period_end": report.period_end.isoformat(),
		"methodology_status": report.methodology_status,
		"insights": [{
			"insight_id": item.insight_id,
			"category": item.category,
			"state": item.state.value,
			"conclusion": item.conclusion,
			"visualisation": {
				"type": item.visualisation.type,
				"title": item.visualisation.title,
				"items": [{
					"label": visual_item.label,
					"state": visual_item.state.value,
					"description": visual_item.description,
				} for visual_item in item.visualisation.items],
			},
		} for item in report.insights],
	}


def _deserialize_report(value) -> EmployerInsightReport:
	data = json.loads(value) if isinstance(value, str) else value
	return EmployerInsightReport(
		period_start=datetime.fromisoformat(data["period_start"]),
		period_end=datetime.fromisoformat(data["period_end"]),
		methodology_status=data["methodology_status"],
		insights=tuple(
			EmployerInsight(
				insight_id=item["insight_id"],
				category=item["category"],
				state=QualitativeState(item["state"]),
				conclusion=item["conclusion"],
				visualisation=Visualisation(
					type=item["visualisation"]["type"],
					title=item["visualisation"]["title"],
					items=tuple(
						VisualisationItem(
							label=visual_item["label"],
							state=QualitativeState(visual_item["state"]),
							description=visual_item["description"],
						)
						for visual_item in item["visualisation"]["items"]
					),
				),
			)
			for item in data["insights"]
		),
	)
