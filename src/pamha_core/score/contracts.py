from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

DATA_PURPOSE_WELLBEING_SCORE = "wellbeing_score"
SCORE_CLINICAL_VALIDATION_STATUS = "not_clinically_validated"
SCORE_LIMITATIONS = (
	"This provisional self-report summary is not a validated psychometric or clinical instrument.",
	"It is not a diagnosis, clinical severity estimate, or evidence that a person is mentally well.",
)


class ObservationOrigin(str, Enum):
	DIRECT_REPORT = "direct_report"
	PLATFORM_DERIVED = "platform_derived"
	MODEL_INFERRED = "model_inferred"


class ScoreStatus(str, Enum):
	SCORED = "scored"
	INSUFFICIENT_DATA = "insufficient_data"


@dataclass(frozen=True)
class WellbeingObservation:
	observation_id: str
	indicator_code: str
	value: float
	observed_at: datetime
	origin: ObservationOrigin
	evidence_ref: str | None = None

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
			not isinstance(self.evidence_ref, str) or not self.evidence_ref.strip()
			or len(self.evidence_ref) > 512
		):
			raise ValueError("evidence_ref must be a non-empty opaque reference of at most 512 characters")


@dataclass(frozen=True)
class WellbeingScoreRequest:
	subject_ref: str
	consent_ref: str
	as_of: datetime
	period_days: int
	observations: tuple[WellbeingObservation, ...]
	contract_version: str = "v1"

	def __post_init__(self) -> None:
		if not isinstance(self.subject_ref, str) or not self.subject_ref.strip():
			raise ValueError("subject_ref is required")
		if not isinstance(self.consent_ref, str) or not self.consent_ref.strip():
			raise ValueError("consent_ref is required")
		if not isinstance(self.as_of, datetime) or self.as_of.tzinfo is None or self.as_of.utcoffset() is None:
			raise ValueError("as_of must include a timezone")
		if not isinstance(self.period_days, int) or isinstance(self.period_days, bool) or self.period_days not in (1, 7, 30):
			raise ValueError("period_days must be 1, 7, or 30")
		if not isinstance(self.observations, tuple) or any(
			not isinstance(item, WellbeingObservation) for item in self.observations
		):
			raise ValueError("observations must contain WellbeingObservation values")
		identifiers = [item.observation_id for item in self.observations]
		if len(set(identifiers)) != len(identifiers):
			raise ValueError("observation_id values must be unique within a request")
		if self.contract_version != "v1":
			raise ValueError("Unsupported score contract version")


@dataclass(frozen=True)
class WellbeingDimensionScore:
	dimension: str
	score: float
	observed_indicators: int
	expected_indicators: int
	coverage: float


@dataclass(frozen=True)
class WellbeingScoreResult:
	score_id: str | None
	tenant_id: str | None
	subject_ref: str
	consent_ref: str
	status: ScoreStatus
	overall_score: float | None
	dimensions: tuple[WellbeingDimensionScore, ...]
	period_start: datetime
	period_end: datetime
	period_days: int
	observed_indicators: int
	expected_indicators: int
	observation_days: int
	data_coverage: float
	temporal_coverage: float
	coverage_confidence: float
	excluded_non_self_report_count: int
	methodology_version: str
	calculated_at: datetime
	previous_score_id: str | None = None
	previous_overall_score: float | None = None
	overall_change: float | None = None
	contract_version: str = "v1"
	clinical_validation_status: str = SCORE_CLINICAL_VALIDATION_STATUS
	limitations: tuple[str, ...] = SCORE_LIMITATIONS

	def __post_init__(self) -> None:
		if not isinstance(self.subject_ref, str) or not self.subject_ref.strip():
			raise ValueError("subject_ref is required")
		if self.tenant_id is not None and (not isinstance(self.tenant_id, str) or not self.tenant_id.strip()):
			raise ValueError("tenant_id must be a non-empty authenticated tenant reference")
		if not isinstance(self.consent_ref, str) or not self.consent_ref.strip():
			raise ValueError("consent_ref is required")
		if self.status is ScoreStatus.SCORED and self.overall_score is None:
			raise ValueError("scored results require an overall score")
		if self.status is ScoreStatus.INSUFFICIENT_DATA and self.overall_score is not None:
			raise ValueError("insufficient-data results cannot contain an overall score")
		for value in (self.data_coverage, self.temporal_coverage, self.coverage_confidence):
			if not 0 <= value <= 1:
				raise ValueError("coverage values must be between 0 and 1")
		if self.contract_version != "v1":
			raise ValueError("Unsupported score result contract version")
		if self.clinical_validation_status != SCORE_CLINICAL_VALIDATION_STATUS:
			raise ValueError("The provisional score cannot claim clinical validation")
		if not isinstance(self.limitations, tuple) or not self.limitations or any(
			not isinstance(limitation, str) or not limitation.strip()
			for limitation in self.limitations
		):
			raise ValueError("limitations must contain non-empty explanatory text")