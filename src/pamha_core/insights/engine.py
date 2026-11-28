from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import fsum

from ..score.contracts import ObservationOrigin
from ..score.engine import INDICATORS, IndicatorDefinition, normalize_indicator_value
from .contracts import (
	HabitRecord,
	InsightClassification,
	InsightObservation,
	InsightRecord,
	InsightReport,
	InsightRequest,
)

INSIGHT_METHODOLOGY_VERSION = "evidence-trends-v1"
HABIT_ANALYSIS_METHODOLOGY_VERSION = "habit-log-summary-v1"
MINIMUM_DAYS_PER_WINDOW = 3
MINIMUM_MEANINGFUL_CHANGE = 15.0
_INDICATOR_BY_CODE = {item.code: item for item in INDICATORS}
_NEXT_STEPS = {
	"stress_level": "You could explore an educational stress-management resource or a brief breathing exercise.",
	"worry_frequency": "You could try a short reflection on what feels within or outside your control.",
	"anxiety_impact": "You could consider discussing ongoing impacts with a qualified support professional.",
	"sleep_quality": "You could consider a consistent, manageable wind-down routine.",
	"energy_level": "You could note which daily routines coincide with changes in reported energy.",
	"perceived_support": "You could consider reaching out to a trusted person or community resource.",
	"loneliness_frequency": "You could explore a low-pressure social activity or peer-support option.",
	"coping_confidence": "You could reflect on which coping practices have felt useful to you.",
}


class WellbeingInsightEngine:
	"""Deterministic trend observations over pre-authorized structured wellbeing inputs."""

	def analyze(
		self, request: InsightRequest, habits: tuple[HabitRecord, ...] = (),
	) -> InsightReport:
		if not isinstance(habits, tuple) or any(
			not isinstance(item, HabitRecord) for item in habits
		):
			raise TypeError("habits must contain HabitRecord values")
		period_end = request.as_of.astimezone(timezone.utc)
		period_start = period_end - timedelta(days=request.period_days)
		comparison_start = period_start - timedelta(days=request.period_days)
		current: dict[tuple[str, ObservationOrigin, datetime.date], list[InsightObservation]] = defaultdict(list)
		previous: dict[tuple[str, ObservationOrigin, datetime.date], list[InsightObservation]] = defaultdict(list)
		excluded_count = 0
		for observation in request.observations:
			indicator = _INDICATOR_BY_CODE.get(observation.indicator_code)
			if indicator is None:
				raise ValueError(f"Unknown indicator_code: {observation.indicator_code}")
			if not indicator.minimum <= observation.value <= indicator.maximum:
				raise ValueError(f"{indicator.code} must be between {indicator.minimum} and {indicator.maximum}")
			observed_at = observation.observed_at.astimezone(timezone.utc)
			if observed_at > period_end or observed_at < comparison_start:
				continue
			if observation.origin is ObservationOrigin.PLATFORM_DERIVED:
				excluded_count += 1
				continue
			day = observed_at.date()
			key = (observation.indicator_code, observation.origin, day)
			if observed_at >= period_start:
				current[key].append(observation)
			else:
				previous[key].append(observation)

		insights = self._trends(current, previous, period_start, period_end, request.period_days)
		insights.extend(self._recurring_topics(request.observations, period_start, period_end, request.period_days))
		insights.extend(self._habit_activity(habits, period_start, period_end, request.period_days))
		current_days = {day for _, _, day in current}
		return InsightReport(
			report_id=str(uuid.uuid4()),
			tenant_id=None,
			subject_ref=request.subject_ref,
			period_start=period_start,
			period_end=period_end,
			insights=tuple(insights),
			observed_days=len(current_days),
			expected_days=request.period_days,
			data_coverage=round(len(current_days) / request.period_days, 4),
			excluded_non_self_report_count=excluded_count,
			methodology_version=INSIGHT_METHODOLOGY_VERSION,
			generated_at=datetime.now(timezone.utc),
		)

	def _habit_activity(
		self,
		habits: tuple[HabitRecord, ...],
		period_start: datetime,
		period_end: datetime,
		period_days: int,
	) -> list[InsightRecord]:
		first_day = period_end.date() - timedelta(days=period_days - 1)
		result = []
		for habit in habits:
			completions = tuple(
				item for item in habit.completion_dates
				if first_day <= item <= period_end.date()
			)
			if not completions:
				continue
			target_count = habit.target_per_week * period_days / 7
			completion_label = "completion" if len(completions) == 1 else "completions"
			target_label = "completion" if target_count == 1 else "completions"
			result.append(InsightRecord(
				insight_id=str(uuid.uuid4()),
				category="habit_activity",
				observation=(
					f"A recorded habit includes {len(completions)} logged {completion_label} "
					f"over {period_days} days, against a target equivalent of "
					f"{target_count:.1f} {target_label}."
				),
				evidence_summary=(
					"Counted user-recorded completion dates within the selected period; "
					"the target was prorated from its weekly frequency."
				),
				evidence_refs=(habit.evidence_ref,),
				period_start=period_start,
				period_end=period_end,
				classification=InsightClassification.DIRECTLY_REPORTED,
				confidence=1.0,
				confidence_basis=(
					"deterministic count of user-recorded dates; entries are not independently verified"
				),
				limitations=(
					"Logged completions may not capture every activity.",
					"This summary does not infer a cause, health status, or clinical significance.",
				),
				suggested_next_steps=(),
				methodology_version=HABIT_ANALYSIS_METHODOLOGY_VERSION,
			))
		return result

	def _trends(self, current, previous, period_start, period_end, period_days) -> list[InsightRecord]:
		current_groups: dict[tuple[str, ObservationOrigin], dict[datetime.date, list[InsightObservation]]] = defaultdict(dict)
		previous_groups: dict[tuple[str, ObservationOrigin], dict[datetime.date, list[InsightObservation]]] = defaultdict(dict)
		for (indicator, origin, day), records in current.items():
			current_groups[(indicator, origin)][day] = records
		for (indicator, origin, day), records in previous.items():
			previous_groups[(indicator, origin)][day] = records
		result = []
		for key, current_by_day in current_groups.items():
			previous_by_day = previous_groups.get(key, {})
			if len(current_by_day) < MINIMUM_DAYS_PER_WINDOW or len(previous_by_day) < MINIMUM_DAYS_PER_WINDOW:
				continue
			indicator_code, origin = key
			definition = _INDICATOR_BY_CODE[indicator_code]
			current_mean = _mean_normalized(definition, current_by_day)
			previous_mean = _mean_normalized(definition, previous_by_day)
			change = current_mean - previous_mean
			if abs(change) < MINIMUM_MEANINGFUL_CHANGE:
				continue
			trend = "improving" if change > 0 else "deteriorating"
			source_label = ("Your self-reported" if origin is ObservationOrigin.DIRECT_REPORT
							else "An inferred")
			indicator_label = definition.label.removeprefix("reported ")
			observations = [item for day_items in current_by_day.values() for item in day_items]
			observations += [item for day_items in previous_by_day.values() for item in day_items]
			result.append(InsightRecord(
				insight_id=str(uuid.uuid4()),
				category="trend_change",
				observation=(f"{source_label} {indicator_label} signal has shifted {trend} across the recent "
							 f"{period_days}-day window compared with the preceding window."),
				evidence_summary=(f"Normalized {indicator_label} indicator mean changed from {previous_mean:.0f} "
							  f"to {current_mean:.0f} (change {change:+.0f}) across "
							  f"{len(previous_by_day)} prior and {len(current_by_day)} recent days."),
				evidence_refs=tuple(dict.fromkeys(item.evidence_ref for item in observations if item.evidence_ref)),
				period_start=period_start - timedelta(days=period_days),
				period_end=period_end,
				classification=(InsightClassification.DIRECTLY_REPORTED
					if origin is ObservationOrigin.DIRECT_REPORT else InsightClassification.INFERRED),
				confidence=min(1.0, min(len(current_by_day), len(previous_by_day)) / period_days),
				confidence_basis="observation-day coverage; not clinical validity or probability of truth",
				limitations=("Self-reported or platform-extracted indicators do not establish clinical status.",
							 "A trend is descriptive and does not establish cause."),
				suggested_next_steps=(_NEXT_STEPS[definition.code],) if definition.code in _NEXT_STEPS else (),
				methodology_version=INSIGHT_METHODOLOGY_VERSION,
			))
		return result

	def _recurring_topics(self, observations, period_start, period_end, period_days) -> list[InsightRecord]:
		topic_days: dict[tuple[str, ObservationOrigin], set[datetime.date]] = defaultdict(set)
		topic_evidence: dict[tuple[str, ObservationOrigin], list[InsightObservation]] = defaultdict(list)
		for item in observations:
			observed_at = item.observed_at.astimezone(timezone.utc)
			if observed_at < period_start or observed_at > period_end:
				continue
			if item.origin is ObservationOrigin.PLATFORM_DERIVED:
				continue
			for topic in item.topic_codes:
				key = (topic, item.origin)
				topic_days[key].add(observed_at.date())
				topic_evidence[key].append(item)
		result = []
		for (topic, origin), days in topic_days.items():
			if len(days) < MINIMUM_DAYS_PER_WINDOW:
				continue
			topic_sentence = (f"Your topic tag '{topic}' appeared in shared wellbeing entries on {len(days)} separate days this period."
				if origin is ObservationOrigin.DIRECT_REPORT else
				f"An inferred topic tag '{topic}' appeared on {len(days)} separate observation days this period.")
			result.append(InsightRecord(
				insight_id=str(uuid.uuid4()),
				category="recurring_topic",
				observation=topic_sentence,
				evidence_summary=f"Counted a platform-normalized topic tag across {len(days)} distinct observation days.",
				evidence_refs=tuple(dict.fromkeys(
					item.evidence_ref for item in topic_evidence[(topic, origin)] if item.evidence_ref)),
				period_start=period_start,
				period_end=period_end,
				classification=(InsightClassification.DIRECTLY_REPORTED
					if origin is ObservationOrigin.DIRECT_REPORT else InsightClassification.INFERRED),
				confidence=min(1.0, len(days) / period_days),
				confidence_basis="distinct-day coverage of normalized topic tags; not topic-classifier accuracy",
				limitations=("Topic tags are supplied by an authorized platform adapter and may be inaccurate.",
							 "Recurrence does not establish cause or clinical significance."),
				suggested_next_steps=("You could reflect on whether this recurring topic feels important to you.",),
				methodology_version=INSIGHT_METHODOLOGY_VERSION,
			))
		return result


def _mean_normalized(indicator: IndicatorDefinition,
					 by_day: dict[datetime.date, list[InsightObservation]]) -> float:
	daily = []
	for observations in by_day.values():
		mean_value = fsum(float(item.value) for item in observations) / len(observations)
		daily.append(normalize_indicator_value(indicator, mean_value))
	return fsum(daily) / len(daily)