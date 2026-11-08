from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from math import fsum

from .contracts import (
	ObservationOrigin,
	ScoreStatus,
	WellbeingDimensionScore,
	WellbeingObservation,
	WellbeingScoreRequest,
	WellbeingScoreResult,
)

SCORE_METHODOLOGY_VERSION = "provisional-self-report-v1"
MINIMUM_DIMENSIONS_FOR_OVERALL_SCORE = 5


@dataclass(frozen=True)
class IndicatorDefinition:
	code: str
	dimension: str
	label: str
	minimum: float
	maximum: float
	higher_is_more_favourable: bool


INDICATORS = (
	IndicatorDefinition("mood_valence", "emotional_wellbeing", "reported mood", 1, 5, True),
	IndicatorDefinition("stress_level", "stress", "reported stress", 0, 4, False),
	IndicatorDefinition("stress_manageability", "stress", "stress manageability", 1, 5, True),
	IndicatorDefinition("worry_frequency", "anxiety_indicators", "reported worry frequency", 0, 4, False),
	IndicatorDefinition("anxiety_impact", "anxiety_indicators", "reported anxiety impact", 0, 4, False),
	IndicatorDefinition("sleep_quality", "sleep_energy", "reported sleep quality", 1, 5, True),
	IndicatorDefinition("energy_level", "sleep_energy", "reported energy", 1, 5, True),
	IndicatorDefinition("perceived_support", "social_connection", "perceived social support", 1, 5, True),
	IndicatorDefinition("loneliness_frequency", "social_connection", "reported loneliness frequency", 0, 4, False),
	IndicatorDefinition("daily_functioning", "daily_functioning", "reported daily functioning", 1, 5, True),
	IndicatorDefinition("concentration", "daily_functioning", "reported concentration", 1, 5, True),
	IndicatorDefinition("coping_confidence", "coping_resilience", "reported coping confidence", 1, 5, True),
	IndicatorDefinition("recovery_confidence", "coping_resilience", "reported recovery confidence", 1, 5, True),
)
_INDICATORS_BY_CODE = {indicator.code: indicator for indicator in INDICATORS}
_DIMENSIONS = tuple(dict.fromkeys(indicator.dimension for indicator in INDICATORS))


class WellbeingScoreEngine:
	"""Deterministic, explicitly provisional scoring of direct self-report indicators."""

	def calculate(self, request: WellbeingScoreRequest) -> WellbeingScoreResult:
		period_end = request.as_of.astimezone(timezone.utc)
		period_start = period_end - timedelta(days=request.period_days)
		daily_values: dict[tuple[str, datetime.date], list[float]] = defaultdict(list)
		observation_dates: set[datetime.date] = set()
		excluded_count = 0
		for observation in request.observations:
			indicator = _INDICATORS_BY_CODE.get(observation.indicator_code)
			if indicator is None:
				raise ValueError(f"Unknown indicator_code: {observation.indicator_code}")
			observed_at = observation.observed_at.astimezone(timezone.utc)
			if observed_at < period_start or observed_at > period_end:
				continue
			if observation.origin is not ObservationOrigin.DIRECT_REPORT:
				excluded_count += 1
				continue
			if not indicator.minimum <= observation.value <= indicator.maximum:
				raise ValueError(f"{indicator.code} must be between {indicator.minimum} and {indicator.maximum}")
			observation_day = observed_at.date()
			daily_values[(indicator.code, observation_day)].append(float(observation.value))
			observation_dates.add(observation_day)

		per_indicator: dict[str, float] = {}
		for indicator in INDICATORS:
			day_scores = []
			for indicator_code, _day in (key for key in daily_values if key[0] == indicator.code):
				values = daily_values[(indicator_code, _day)]
				day_value = fsum(values) / len(values)
				day_scores.append(normalize_indicator_value(indicator, day_value))
			if day_scores:
				per_indicator[indicator.code] = fsum(day_scores) / len(day_scores)

		dimension_scores: list[WellbeingDimensionScore] = []
		for dimension in _DIMENSIONS:
			dimension_indicators = [item for item in INDICATORS if item.dimension == dimension]
			observed_values = [per_indicator[item.code] for item in dimension_indicators if item.code in per_indicator]
			if observed_values:
				dimension_scores.append(WellbeingDimensionScore(
					dimension=dimension,
					score=round(fsum(observed_values) / len(observed_values), 2),
					observed_indicators=len(observed_values),
					expected_indicators=len(dimension_indicators),
					coverage=len(observed_values) / len(dimension_indicators),
				))

		observed_indicators = len(per_indicator)
		data_coverage = observed_indicators / len(INDICATORS)
		temporal_coverage = min(1.0, len(observation_dates) / request.period_days)
		coverage_confidence = data_coverage * temporal_coverage
		minimum_days = 1 if request.period_days == 1 else 3
		sufficient = (len(dimension_scores) >= MINIMUM_DIMENSIONS_FOR_OVERALL_SCORE
				  and len(observation_dates) >= minimum_days)
		status = ScoreStatus.SCORED if sufficient else ScoreStatus.INSUFFICIENT_DATA
		overall_score = round(fsum(item.score for item in dimension_scores) / len(dimension_scores), 2) if sufficient else None
		return WellbeingScoreResult(
			score_id=None,
			tenant_id=None,
			subject_ref=request.subject_ref,
			consent_ref=request.consent_ref,
			status=status,
			overall_score=overall_score,
			dimensions=tuple(dimension_scores),
			period_start=period_start,
			period_end=period_end,
			period_days=request.period_days,
			observed_indicators=observed_indicators,
			expected_indicators=len(INDICATORS),
			observation_days=len(observation_dates),
			data_coverage=round(data_coverage, 4),
			temporal_coverage=round(temporal_coverage, 4),
			coverage_confidence=round(coverage_confidence, 4),
			excluded_non_self_report_count=excluded_count,
			methodology_version=SCORE_METHODOLOGY_VERSION,
			calculated_at=datetime.now(timezone.utc),
		)


def normalize_indicator_value(indicator: IndicatorDefinition, value: float) -> float:
	proportion = (value - indicator.minimum) / (indicator.maximum - indicator.minimum)
	if not indicator.higher_is_more_favourable:
		proportion = 1 - proportion
	return proportion * 100