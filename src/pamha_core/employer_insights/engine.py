from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import fsum

from ..insights.contracts import InsightObservation, InsightRequest
from ..insights.engine import WellbeingInsightEngine
from ..score.contracts import (
	ObservationOrigin,
	WellbeingObservation,
	WellbeingScoreRequest,
)
from ..score.engine import (
	INDICATORS,
	WellbeingScoreEngine,
	normalize_indicator_value,
)
from .contracts import (
	ALLOWED_INDICATORS,
	INDICATOR_DEFINITIONS,
	MINIMUM_COHORT_SIZE,
	EmployerInsight,
	EmployerInsightObservation,
	EmployerInsightReport,
	QualitativeState,
	Visualisation,
	VisualisationItem,
)

_CATALOGUE = (
	("weekday_pattern", "qualitative_trend", "Weekday pattern"),
	("trend_vs_prior", "qualitative_trend", "Recent trend"),
	("sleep_energy_pattern", "insight_matrix", "Sleep and energy"),
	("connection_pattern", "insight_matrix", "Connection and support"),
	("recovery_after_peaks", "insight_matrix", "Recovery after demanding periods"),
	("seasonal_pattern", "qualitative_trend", "Seasonal pattern"),
	("programme_uptake_signal", "action_table", "Programme uptake signal"),
)
_CONCLUSIONS = {
	QualitativeState.IMPROVING: "Recent self-reported signals show a generally more favourable pattern.",
	QualitativeState.STABLE: "Recent self-reported signals show no clear change in the observed pattern.",
	QualitativeState.NEEDS_ATTENTION: "Recent self-reported signals show a less favourable pattern.",
	QualitativeState.MIXED: "Recent self-reported signals vary across the observed pattern.",
	QualitativeState.INSUFFICIENT_EVIDENCE: "There is not enough suitably protected evidence to describe this pattern.",
}
_SCORE_ENGINE = WellbeingScoreEngine()
_INSIGHT_ENGINE = WellbeingInsightEngine()


class EmployerInsightsEngine:
	"""Compute qualitative cohort conclusions from consented structured self-reports."""

	def analyze(
		self,
		observations: tuple[EmployerInsightObservation, ...],
		period_start: datetime,
		period_end: datetime,
		*,
		prior_period_suppressed: bool = False,
		seasonal_period_suppressed: bool = False,
	) -> EmployerInsightReport:
		if not isinstance(observations, tuple) or any(
			not isinstance(item, EmployerInsightObservation) for item in observations
		):
			raise TypeError("observations must contain employer insight observations")
		if (
			not isinstance(period_start, datetime)
			or not isinstance(period_end, datetime)
			or period_start.tzinfo is None
			or period_end.tzinfo is None
			or period_end - period_start != timedelta(days=7)
		):
			raise ValueError("the analysis period must be a seven-day UTC week")
		current_start = period_start.astimezone(timezone.utc)
		current_end = period_end.astimezone(timezone.utc)
		previous_start = current_start - timedelta(days=7)
		seasonal_start = current_start - timedelta(weeks=52)
		previous_end = current_start
		seasonal_end = seasonal_start + timedelta(days=7)
		grouped: dict[str, list[EmployerInsightObservation]] = defaultdict(list)
		for observation in observations:
			if seasonal_start <= observation.observed_at < current_end:
				grouped[observation.subject_id].append(observation)
		current_cohort_sufficient = _all_slices_meet_threshold(
			tuple(item for rows in grouped.values() for item in rows),
			current_start,
			current_end,
		)
		if not current_cohort_sufficient:
			return self._report(current_start, current_end, {})
		previous_cohort_sufficient = not prior_period_suppressed and _all_slices_meet_threshold(
			tuple(item for rows in grouped.values() for item in rows),
			previous_start,
			previous_end,
		)
		seasonal_cohort_sufficient = not seasonal_period_suppressed and _all_slices_meet_threshold(
			tuple(item for rows in grouped.values() for item in rows),
			seasonal_start,
			seasonal_end,
		)

		subject_trends: list[QualitativeState] = []
		trend_subjects: set[str] = set()
		dimension_changes: dict[str, list[float]] = defaultdict(list)
		dimension_subjects: dict[str, set[str]] = defaultdict(set)
		seasonal_changes: list[float] = []
		seasonal_subjects: set[str] = set()
		weekday_values: dict[int, dict[str, list[float]]] = defaultdict(
			lambda: defaultdict(list),
		)
		recovery_changes: list[float] = []
		recovery_subjects: set[str] = set()

		for subject_id, subject_rows in grouped.items():
			current_rows = tuple(
				item for item in subject_rows
				if current_start <= item.observed_at < current_end
			)
			previous_rows = tuple(
				item for item in subject_rows
				if previous_start <= item.observed_at < current_start
			)
			seasonal_rows = tuple(
				item for item in subject_rows
				if seasonal_start <= item.observed_at < seasonal_start + timedelta(days=7)
			)
			current_score = _score_window(subject_id, current_rows, current_end)
			previous_score = _score_window(subject_id, previous_rows, current_start)
			if (
				previous_cohort_sufficient
				and current_score is not None
				and previous_score is not None
			):
				trend_subjects.add(subject_id)
				combined_rows = tuple(
					item for item in subject_rows
					if previous_start <= item.observed_at < current_end
				)
				insight_request = InsightRequest(
					subject_ref=subject_id,
					consent_ref=current_rows[-1].consent_ref,
					as_of=current_end - timedelta(microseconds=1),
					period_days=7,
					observations=tuple(
						InsightObservation(
							observation_id=item.observation_id,
							indicator_code=item.indicator_code,
							value=item.value,
							observed_at=item.observed_at,
							origin=ObservationOrigin.DIRECT_REPORT,
						)
						for item in combined_rows
					),
				)
				insight_report = _INSIGHT_ENGINE.analyze(insight_request)
				reported_trends = [
					item for item in insight_report.insights
					if item.category == "trend_change"
				]
				subject_trends.append(
					_aggregate_states([
						QualitativeState.IMPROVING
						if " improving " in item.observation
						else QualitativeState.NEEDS_ATTENTION
						for item in reported_trends
					]) if reported_trends else QualitativeState.STABLE
				)
				previous_dimensions = {
					item.dimension: item.score for item in previous_score.dimensions
				}
				for dimension in ("sleep_energy", "social_connection"):
					current_value = next(
						(item.score for item in current_score.dimensions if item.dimension == dimension),
						None,
					)
					previous_value = previous_dimensions.get(dimension)
					if current_value is not None and previous_value is not None:
						dimension_changes[dimension].append(current_value - previous_value)
						dimension_subjects[dimension].add(subject_id)
			if seasonal_cohort_sufficient:
				seasonal_score = _score_window(
					subject_id, seasonal_rows, seasonal_end,
				)
				if current_score is not None and seasonal_score is not None:
					seasonal_changes.append(
						current_score.overall_score - seasonal_score.overall_score,
					)
					seasonal_subjects.add(subject_id)
			for item in current_rows:
				definition = next(
					definition for definition in _SCORE_INDICATORS
					if definition.code == item.indicator_code
				)
				weekday_values[item.observed_at.weekday()][subject_id].append(
					normalize_indicator_value(definition, item.value),
				)
			subject_recovery_changes = _recovery_after_peak(
				subject_rows, current_start, current_end,
			)
			if subject_recovery_changes:
				recovery_changes.append(fsum(subject_recovery_changes) / len(subject_recovery_changes))
				recovery_subjects.add(subject_id)

		weekday_state = _weekday_state(weekday_values)
		trend_state = (
			_aggregate_states(subject_trends)
			if _subject_subset_meets_threshold(
				trend_subjects,
				grouped,
				((current_start, current_end), (previous_start, previous_end)),
			)
			else QualitativeState.INSUFFICIENT_EVIDENCE
		)
		dimension_states = {
			dimension: (
				_aggregate_changes(changes)
				if _subject_subset_meets_threshold(
					dimension_subjects[dimension],
					grouped,
					((current_start, current_end), (previous_start, previous_end)),
				)
				else QualitativeState.INSUFFICIENT_EVIDENCE
			)
			for dimension, changes in dimension_changes.items()
		}
		seasonal_state = (
			_aggregate_changes(seasonal_changes)
			if _subject_subset_meets_threshold(
				seasonal_subjects,
				grouped,
				((current_start, current_end), (seasonal_start, seasonal_end)),
			)
			else QualitativeState.INSUFFICIENT_EVIDENCE
		)
		recovery_state = (
			_aggregate_changes(recovery_changes)
			if _subject_subset_meets_threshold(
				recovery_subjects,
				grouped,
				((current_start, current_end),),
			)
			else QualitativeState.INSUFFICIENT_EVIDENCE
		)
		return self._report(current_start, current_end, {
			"weekday_pattern": weekday_state,
			"trend_vs_prior": trend_state,
			"sleep_energy_pattern": dimension_states.get(
				"sleep_energy", QualitativeState.INSUFFICIENT_EVIDENCE,
			),
			"connection_pattern": dimension_states.get(
				"social_connection", QualitativeState.INSUFFICIENT_EVIDENCE,
			),
			"recovery_after_peaks": recovery_state,
			"seasonal_pattern": seasonal_state,
		})

	@staticmethod
	def _report(
		period_start: datetime,
		period_end: datetime,
		states: dict[str, QualitativeState],
	) -> EmployerInsightReport:
		items = []
		for category, visualisation_type, title in _CATALOGUE:
			state = states.get(category, QualitativeState.INSUFFICIENT_EVIDENCE)
			description = (
				"The approved uptake source is not configured for this provisional capability."
				if category == "programme_uptake_signal"
				else _CONCLUSIONS[state]
			)
			visualisation = Visualisation(
				type=visualisation_type,
				title=title,
				items=(VisualisationItem(
					label="Observed pattern",
					state=state,
					description=description,
				),),
			)
			items.append(EmployerInsight(
				insight_id=category,
				category=category,
				state=state,
				conclusion=description,
				visualisation=visualisation,
			))
		return EmployerInsightReport(period_start, period_end, tuple(items))


def _all_slices_meet_threshold(
	observations: tuple[EmployerInsightObservation, ...],
	period_start: datetime,
	period_end: datetime,
) -> bool:
	current = tuple(
		item for item in observations if period_start <= item.observed_at < period_end
	)
	if len({item.subject_id for item in current}) < MINIMUM_COHORT_SIZE:
		return False
	subject_context: dict[str, tuple[str, str]] = {}
	for item in current:
		context = (item.age_band, item.organizational_unit)
		previous = subject_context.setdefault(item.subject_id, context)
		if previous != context:
			return False

	counts: dict[tuple[object, ...], set[str]] = defaultdict(set)
	age_bands = set()
	organization_units = set()
	for item in current:
		weekday = item.observed_at.weekday()
		age_bands.add(item.age_band)
		organization_units.add(item.organizational_unit)
		for key in (
			("weekday", weekday),
			("age_band", item.age_band),
			("organizational_unit", item.organizational_unit),
			("age_band", item.age_band, "organizational_unit", item.organizational_unit),
			("weekday", weekday, "age_band", item.age_band),
			("weekday", weekday, "organizational_unit", item.organizational_unit),
			("weekday", weekday, "age_band", item.age_band,
			 "organizational_unit", item.organizational_unit),
		):
			counts[key].add(item.subject_id)
	if any(len(subjects) < MINIMUM_COHORT_SIZE for subjects in counts.values()):
		return False
	weekday_subjects = {
		weekday: counts.get(("weekday", weekday), set())
		for weekday in range(7)
	}
	return (
		all(len(subjects) >= MINIMUM_COHORT_SIZE for subjects in weekday_subjects.values())
		and all(
			len(counts.get(("age_band", age_band), ())) >= MINIMUM_COHORT_SIZE
			for age_band in age_bands
		)
		and all(
			len(counts.get(("organizational_unit", unit), ())) >= MINIMUM_COHORT_SIZE
			for unit in organization_units
		)
	)


def _subject_subset_meets_threshold(
	subject_ids: set[str],
	grouped: dict[str, list[EmployerInsightObservation]],
	periods: tuple[tuple[datetime, datetime], ...],
) -> bool:
	if not subject_ids:
		return False
	for period_start, period_end in periods:
		observations = tuple(
			item
			for subject_id in subject_ids
			for item in grouped.get(subject_id, ())
			if period_start <= item.observed_at < period_end
		)
		if not _all_slices_meet_threshold(observations, period_start, period_end):
			return False
	return True


def _score_window(subject_id, observations, period_end):
	if not observations:
		return None
	consent_ref = observations[-1].consent_ref
	score_observations = tuple(
		WellbeingObservation(
			observation_id=item.observation_id,
			indicator_code=item.indicator_code,
			value=item.value,
			observed_at=item.observed_at,
			origin=ObservationOrigin.DIRECT_REPORT,
		)
		for item in observations
	)
	result = _SCORE_ENGINE.calculate(WellbeingScoreRequest(
		subject_ref=subject_id,
		consent_ref=consent_ref,
		as_of=period_end - timedelta(microseconds=1),
		period_days=7,
		observations=score_observations,
	))
	return result if result.overall_score is not None else None


def _aggregate_states(states: list[QualitativeState]) -> QualitativeState:
	if not states:
		return QualitativeState.INSUFFICIENT_EVIDENCE
	if QualitativeState.MIXED in states or (
		QualitativeState.IMPROVING in states
		and QualitativeState.NEEDS_ATTENTION in states
	):
		return QualitativeState.MIXED
	if QualitativeState.IMPROVING in states:
		return QualitativeState.IMPROVING
	if QualitativeState.NEEDS_ATTENTION in states:
		return QualitativeState.NEEDS_ATTENTION
	return QualitativeState.STABLE


def _aggregate_changes(changes: list[float]) -> QualitativeState:
	if not changes:
		return QualitativeState.INSUFFICIENT_EVIDENCE
	return _classify_change(fsum(changes) / len(changes), 0.0)


def _classify_change(current: float | None, previous: float | None) -> QualitativeState:
	if current is None or previous is None:
		return QualitativeState.INSUFFICIENT_EVIDENCE
	change = current - previous
	if change >= 8:
		return QualitativeState.IMPROVING
	if change <= -8:
		return QualitativeState.NEEDS_ATTENTION
	return QualitativeState.STABLE


def _weekday_state(
	values: dict[int, dict[str, list[float]]],
) -> QualitativeState:
	if set(values) != set(range(7)) or any(not values[day] for day in range(7)):
		return QualitativeState.INSUFFICIENT_EVIDENCE
	means = [
		fsum(
			fsum(subject_values) / len(subject_values)
			for subject_values in values[day].values()
		) / len(values[day])
		for day in range(7)
	]
	if max(means) - min(means) < 15:
		return QualitativeState.STABLE
	if means[-2] > means[0] and means[-1] > means[0]:
		return QualitativeState.IMPROVING
	if means[-2] < means[0] and means[-1] < means[0]:
		return QualitativeState.NEEDS_ATTENTION
	return QualitativeState.MIXED


def _recovery_after_peak(observations, period_start, period_end) -> list[float]:
	by_day: dict[object, dict[str, list[float]]] = defaultdict(lambda: defaultdict(list))
	for item in observations:
		if period_start <= item.observed_at < period_end:
			by_day[item.observed_at.date()][item.indicator_code].append(float(item.value))
	stress_days = sorted(
		day for day, indicators in by_day.items()
		if indicators.get("stress_level")
		and fsum(indicators["stress_level"]) / len(indicators["stress_level"]) >= 3
	)
	changes = []
	for peak_day in stress_days:
		peak_index = sorted(by_day).index(peak_day)
		later_days = sorted(by_day)[peak_index + 1:]
		if not later_days:
			continue
		recovery = [
			value
			for day in later_days
			for value in by_day[day].get("recovery_confidence", ())
		]
		if recovery:
			recovery_indicator = INDICATOR_DEFINITIONS["recovery_confidence"]
			normalized = [
				normalize_indicator_value(recovery_indicator, value)
				for value in recovery
			]
			changes.append(fsum(normalized) / len(normalized) - 50.0)
	return changes


_SCORE_INDICATORS = tuple(
	item for item in INDICATORS if item.code in ALLOWED_INDICATORS
)
