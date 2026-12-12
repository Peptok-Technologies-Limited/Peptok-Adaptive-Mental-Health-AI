from __future__ import annotations

import math
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum

from ..score.engine import INDICATORS

EMPLOYER_INSIGHTS_PURPOSE = "employer_insights"
EMPLOYER_INSIGHTS_METHODOLOGY = "provisional-not-clinically-validated-v1"
MINIMUM_COHORT_SIZE = 20
AGE_BANDS = frozenset({"18-24", "25-34", "35-44", "45-54", "55-64", "65-plus"})
ALLOWED_INDICATORS = frozenset({
	"mood_valence",
	"stress_level",
	"stress_manageability",
	"worry_frequency",
	"sleep_quality",
	"energy_level",
	"perceived_support",
	"loneliness_frequency",
	"daily_functioning",
	"concentration",
	"coping_confidence",
	"recovery_confidence",
})
INDICATOR_DEFINITIONS = {
	item.code: item for item in INDICATORS if item.code in ALLOWED_INDICATORS
}
PSEUDONYM_PATTERN = re.compile(r"^hmac-sha256:v1:[0-9a-f]{64}$")
OPAQUE_CODE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,31}$")
CONSENT_REFERENCE_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")


class QualitativeState(StrEnum):
	IMPROVING = "improving"
	STABLE = "stable"
	NEEDS_ATTENTION = "needs_attention"
	MIXED = "mixed"
	INSUFFICIENT_EVIDENCE = "insufficient_evidence"


@dataclass(frozen=True)
class EmployerInsightObservation:
	observation_id: str
	subject_id: str
	consent_ref: str
	observed_at: datetime
	indicator_code: str
	value: float
	age_band: str
	organizational_unit: str

	def __post_init__(self) -> None:
		if not isinstance(self.observation_id, str):
			raise ValueError("observation_id must be a UUID")
		try:
			uuid.UUID(self.observation_id)
		except (ValueError, TypeError, AttributeError) as error:
			raise ValueError("observation_id must be a UUID") from error
		if not isinstance(self.subject_id, str) or not PSEUDONYM_PATTERN.fullmatch(self.subject_id):
			raise ValueError("subject_id must be a tenant-keyed HMAC-SHA-256 pseudonym")
		if not isinstance(self.consent_ref, str) or not CONSENT_REFERENCE_PATTERN.fullmatch(self.consent_ref):
			raise ValueError("consent_ref must be an opaque reference")
		if (
			not isinstance(self.observed_at, datetime)
			or self.observed_at.tzinfo is None
			or self.observed_at.utcoffset() != timezone.utc.utcoffset(self.observed_at)
		):
			raise ValueError("observed_at must be a UTC timestamp")
		if not isinstance(self.indicator_code, str):
			raise ValueError("indicator_code is not approved for employer insights")
		definition = INDICATOR_DEFINITIONS.get(self.indicator_code)
		if definition is None:
			raise ValueError("indicator_code is not approved for employer insights")
		if (
			isinstance(self.value, bool)
			or not isinstance(self.value, (int, float))
			or not math.isfinite(self.value)
			or not definition.minimum <= self.value <= definition.maximum
		):
			raise ValueError("value is outside the approved indicator range")
		if not isinstance(self.age_band, str) or self.age_band not in AGE_BANDS:
			raise ValueError("age_band is not an approved coarse age band")
		if (
			not isinstance(self.organizational_unit, str)
			or not OPAQUE_CODE_PATTERN.fullmatch(self.organizational_unit)
		):
			raise ValueError("organizational_unit must be an opaque tenant-defined code")


@dataclass(frozen=True)
class VisualisationItem:
	label: str
	state: QualitativeState
	description: str

	def __post_init__(self) -> None:
		if (
			not isinstance(self.label, str)
			or not isinstance(self.description, str)
			or not self.label.strip()
			or not self.description.strip()
		):
			raise ValueError("visualisation labels and descriptions must be non-empty")
		if not isinstance(self.state, QualitativeState):
			raise ValueError("visualisation state must be qualitative")


@dataclass(frozen=True)
class Visualisation:
	type: str
	title: str
	items: tuple[VisualisationItem, ...]

	def __post_init__(self) -> None:
		if not isinstance(self.type, str) or self.type not in {
			"qualitative_trend", "insight_matrix", "action_table",
		}:
			raise ValueError("unsupported visualisation type")
		if not isinstance(self.title, str) or not self.title.strip() or not self.items:
			raise ValueError("visualisations require a title and at least one item")


@dataclass(frozen=True)
class EmployerInsight:
	insight_id: str
	category: str
	state: QualitativeState
	conclusion: str
	visualisation: Visualisation

	def __post_init__(self) -> None:
		if not self.insight_id.strip() or not self.category.strip() or not self.conclusion.strip():
			raise ValueError("insight fields must be non-empty")
		if not isinstance(self.state, QualitativeState):
			raise ValueError("state must be qualitative")


@dataclass(frozen=True)
class EmployerInsightReport:
	period_start: datetime
	period_end: datetime
	insights: tuple[EmployerInsight, ...]
	methodology_status: str = EMPLOYER_INSIGHTS_METHODOLOGY

	def __post_init__(self) -> None:
		if self.methodology_status != EMPLOYER_INSIGHTS_METHODOLOGY:
			raise ValueError("employer insight methodology must remain explicitly provisional")
		if tuple(item.category for item in self.insights) != (
			"weekday_pattern",
			"trend_vs_prior",
			"sleep_energy_pattern",
			"connection_pattern",
			"recovery_after_peaks",
			"seasonal_pattern",
			"programme_uptake_signal",
		):
			raise ValueError("report must include the fixed employer insight catalogue")
