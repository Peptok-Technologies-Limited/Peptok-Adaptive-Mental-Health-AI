from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Protocol

from ..storage_security import require_local_sqlite
from ..timeouts import connect_sqlite
from .contracts import (
	SCORE_CLINICAL_VALIDATION_STATUS,
	SCORE_LIMITATIONS,
	ScoreStatus,
	WellbeingDimensionScore,
	WellbeingScoreResult,
)


class ScoreRepository(Protocol):
	def save(self, tenant_id: str, result: WellbeingScoreResult) -> None: ...
	def latest(self, tenant_id: str, subject_ref: str, before: datetime) -> WellbeingScoreResult | None: ...
	def history(self, tenant_id: str, subject_ref: str, limit: int) -> tuple[WellbeingScoreResult, ...]: ...
	def delete_subject(self, tenant_id: str, subject_ref: str) -> int: ...
	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool: ...


class SQLiteScoreRepository:
	"""Tenant-scoped storage for derived reports only; raw observations are not retained."""

	def __init__(self, path: Path):
		require_local_sqlite("PAMHA_ENVIRONMENT")
		self.path = path.resolve()
		self.path.parent.mkdir(parents=True, exist_ok=True)
		with self._connect() as connection:
			connection.execute("""CREATE TABLE IF NOT EXISTS score_records (
				tenant_id TEXT NOT NULL,
				score_id TEXT NOT NULL,
				subject_ref TEXT NOT NULL,
				period_end TEXT NOT NULL,
				calculated_at TEXT NOT NULL,
				result_json TEXT NOT NULL,
				PRIMARY KEY (tenant_id, score_id)
			)""")
			connection.execute("""CREATE INDEX IF NOT EXISTS score_history_idx
				ON score_records(tenant_id, subject_ref, calculated_at DESC)""")

	def _connect(self) -> sqlite3.Connection:
		connection = connect_sqlite(self.path, timeout_seconds=5)
		connection.row_factory = sqlite3.Row
		return connection

	def save(self, tenant_id: str, result: WellbeingScoreResult) -> None:
		if not tenant_id.strip() or result.score_id is None or result.tenant_id != tenant_id:
			raise ValueError("authenticated tenant_id and score_id are required for persisted scores")
		serialized = _serialize(result)
		with self._connect() as connection:
			connection.execute("""INSERT INTO score_records (
				tenant_id, score_id, subject_ref, period_end, calculated_at, result_json
			) VALUES (?, ?, ?, ?, ?, ?)""", (
				tenant_id, result.score_id, result.subject_ref, result.period_end.isoformat(),
				result.calculated_at.isoformat(), json.dumps(serialized, sort_keys=True, allow_nan=False),
			))

	def latest(self, tenant_id: str, subject_ref: str, before: datetime) -> WellbeingScoreResult | None:
		with self._connect() as connection:
			row = connection.execute("""SELECT result_json FROM score_records
				WHERE tenant_id = ? AND subject_ref = ? AND period_end < ?
				ORDER BY period_end DESC, calculated_at DESC LIMIT 1""",
				(tenant_id, subject_ref, before.isoformat())).fetchone()
			return _deserialize(row["result_json"]) if row else None

	def history(self, tenant_id: str, subject_ref: str, limit: int = 100) -> tuple[WellbeingScoreResult, ...]:
		if not 1 <= limit <= 500:
			raise ValueError("history limit must be between 1 and 500")
		with self._connect() as connection:
			rows = connection.execute("""SELECT result_json FROM score_records
				WHERE tenant_id = ? AND subject_ref = ?
				ORDER BY period_end DESC, calculated_at DESC LIMIT ?""",
				(tenant_id, subject_ref, limit)).fetchall()
			return tuple(_deserialize(row["result_json"]) for row in rows)

	def delete_subject(self, tenant_id: str, subject_ref: str) -> int:
		with self._connect() as connection:
			cursor = connection.execute("DELETE FROM score_records WHERE tenant_id = ? AND subject_ref = ?",
										(tenant_id, subject_ref))
			return cursor.rowcount

	def contains_subject(self, tenant_id: str, subject_ref: str) -> bool:
		with self._connect() as connection:
			row = connection.execute("""
				SELECT EXISTS (
					SELECT 1 FROM score_records
					WHERE tenant_id = ? AND subject_ref = ?
				)
			""", (tenant_id, subject_ref)).fetchone()
		return bool(row[0])


def _serialize(result: WellbeingScoreResult) -> dict:
	return {
		"score_id": result.score_id,
		"tenant_id": result.tenant_id,
		"subject_ref": result.subject_ref,
		"consent_ref": result.consent_ref,
		"status": result.status.value,
		"overall_score": result.overall_score,
		"dimensions": [item.__dict__ for item in result.dimensions],
		"period_start": result.period_start.isoformat(),
		"period_end": result.period_end.isoformat(),
		"period_days": result.period_days,
		"observed_indicators": result.observed_indicators,
		"expected_indicators": result.expected_indicators,
		"observation_days": result.observation_days,
		"data_coverage": result.data_coverage,
		"temporal_coverage": result.temporal_coverage,
		"coverage_confidence": result.coverage_confidence,
		"excluded_non_self_report_count": result.excluded_non_self_report_count,
		"methodology_version": result.methodology_version,
		"calculated_at": result.calculated_at.isoformat(),
		"previous_score_id": result.previous_score_id,
		"previous_overall_score": result.previous_overall_score,
		"overall_change": result.overall_change,
		"clinical_validation_status": result.clinical_validation_status,
		"limitations": list(result.limitations),
		"contract_version": result.contract_version,
	}


def _deserialize(value: str | dict) -> WellbeingScoreResult:
	data = json.loads(value) if isinstance(value, str) else value
	return WellbeingScoreResult(
		score_id=data["score_id"],
		tenant_id=data["tenant_id"],
		subject_ref=data["subject_ref"],
		consent_ref=data["consent_ref"],
		status=ScoreStatus(data["status"]),
		overall_score=data["overall_score"],
		dimensions=tuple(WellbeingDimensionScore(**item) for item in data["dimensions"]),
		period_start=datetime.fromisoformat(data["period_start"]),
		period_end=datetime.fromisoformat(data["period_end"]),
		period_days=data["period_days"],
		observed_indicators=data["observed_indicators"],
		expected_indicators=data["expected_indicators"],
		observation_days=data["observation_days"],
		data_coverage=data["data_coverage"],
		temporal_coverage=data["temporal_coverage"],
		coverage_confidence=data["coverage_confidence"],
		excluded_non_self_report_count=data["excluded_non_self_report_count"],
		methodology_version=data["methodology_version"],
		calculated_at=datetime.fromisoformat(data["calculated_at"]),
		previous_score_id=data["previous_score_id"],
		previous_overall_score=data["previous_overall_score"],
		overall_change=data["overall_change"],
		contract_version=data["contract_version"],
		clinical_validation_status=data.get(
			"clinical_validation_status", SCORE_CLINICAL_VALIDATION_STATUS,
		),
		limitations=tuple(data.get("limitations", SCORE_LIMITATIONS)),
	)