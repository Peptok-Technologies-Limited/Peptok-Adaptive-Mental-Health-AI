from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ..score.contracts import ObservationOrigin

DATA_PURPOSE_WELLBEING_INSIGHTS = "wellbeing_insights"


class InsightClassification(str, Enum):
	DIRECTLY_REPORTED = "directly_reported"
	INFERRED = "inferred"


@dataclass(frozen=True)
class InsightObservation:
	observation_id: str
	indicator_code: str
	value: float
	observed_at: datetime
	origin: ObservationOrigin
	evidence_ref: str | None = None
	topic_codes: tuple[str, ...] = ()

	def __post_init__(self) -> None:
		if not isinstance(self.observation_id, str) or not self.observation_id.strip():
			raise ValueError("observation_id is required")
		if not isinstance(self.indicator_code, str) or not self.indicator_code.strip():
			raise ValueError("indicator_code is required")
		if isinstance(self.value, bool) or not isinstance(self.value, (int, float)):
			raise ValueError("value must be numeric")
		if not isinstance(self.observed_at, datetime) or self.observed_at.tzinfo is None or self.observed_at.utcoffset() is None:
			raise ValueError("observed_at must include a timezone")
		if not isinstance(self.origin, ObservationOrigin):
			raise ValueError("origin must be a supported observation origin")
		if self.evidence_ref is not None and (
			not isinstance(self.evidence_ref, str) or not self.evidence_ref.strip() or len(self.evidence_ref) > 512
		):
			raise ValueError("evidence_ref must be a non-empty opaque reference")
		if not isinstance(self.topic_codes, tuple) or any(
			not isinstance(code, str) or not code.strip() or len(code) > 64 for code in self.topic_codes
		):
			raise ValueError("topic_codes must contain short non-empty codes")


@dataclass(frozen=True)
class InsightRequest:
	subject_ref: str
	consent_ref: str
	as_of: datetime
	period_days: int
	observations: tuple[InsightObservation, ...]
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		for field_name, value in (("subject_ref", self.subject_ref), ("consent_ref", self.consent_ref)):
			if not isinstance(value, str) or not value.strip():
				raise ValueError(f"{field_name} is required")
		if not isinstance(self.as_of, datetime) or self.as_of.tzinfo is None or self.as_of.utcoffset() is None:
			raise ValueError("as_of must include a timezone")
		if not isinstance(self.period_days, int) or isinstance(self.period_days, bool) or self.period_days not in (7, 30):
			raise ValueError("period_days must be 7 or 30")
		if not isinstance(self.observations, tuple) or any(
			not isinstance(item, InsightObservation) for item in self.observations
		):
			raise ValueError("observations must contain InsightObservation values")
		if len({item.observation_id for item in self.observations}) != len(self.observations):
			raise ValueError("observation_id values must be unique within a request")
		if self.contract_version != "v1":
			raise ValueError("Unsupported insights contract version")


@dataclass(frozen=True)
class InsightRecord:
	insight_id: str
	category: str
	observation: str
	evidence_summary: str
	evidence_refs: tuple[str, ...]
	period_start: datetime
	period_end: datetime
	classification: InsightClassification
	confidence: float
	confidence_basis: str
	limitations: tuple[str, ...]
	suggested_next_steps: tuple[str, ...]
	methodology_version: str

	def __post_init__(self) -> None:
		if not isinstance(self.insight_id, str) or not self.insight_id.strip():
			raise ValueError("insight_id is required")
		if not isinstance(self.observation, str) or not self.observation.strip():
			raise ValueError("observation is required")
		if not isinstance(self.classification, InsightClassification):
			raise ValueError("classification must be supported")
		if not 0 <= self.confidence <= 1:
			raise ValueError("confidence must be between 0 and 1")
		for value in (self.period_start, self.period_end):
			if value.tzinfo is None or value.utcoffset() is None:
				raise ValueError("insight periods must include timezones")
		if not self.methodology_version.strip():
			raise ValueError("methodology_version is required")


@dataclass(frozen=True)
class InsightReport:
	report_id: str
	tenant_id: str | None
	subject_ref: str
	period_start: datetime
	period_end: datetime
	insights: tuple[InsightRecord, ...]
	observed_days: int
	expected_days: int
	data_coverage: float
	excluded_non_self_report_count: int
	methodology_version: str
	generated_at: datetime
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		if not isinstance(self.report_id, str) or not self.report_id.strip():
			raise ValueError("report_id is required")
		if not isinstance(self.subject_ref, str) or not self.subject_ref.strip():
			raise ValueError("subject_ref is required")
		if self.tenant_id is not None and (not isinstance(self.tenant_id, str) or not self.tenant_id.strip()):
			raise ValueError("tenant_id must be a non-empty authenticated tenant reference")
		if self.contract_version != "v1":
			raise ValueError("Unsupported insights report version")