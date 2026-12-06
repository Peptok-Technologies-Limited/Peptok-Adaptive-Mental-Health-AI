from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from math import fsum
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import EvidenceClass, StateObservation

_MINIMUM_TREND_DAYS = 3
_MINIMUM_ASSOCIATION_DAYS = 30
_MAX_EVIDENCE_REFERENCES = 100
_MAX_ANALYSIS_GROUPS = 100


@dataclass(frozen=True)
class LongitudinalAnalysisReport:
	as_of: datetime
	window_start: datetime
	window_days: int
	timezone_name: str
	changes: tuple[dict[str, object], ...]
	temporal_patterns: tuple[dict[str, object], ...]
	associations: tuple[dict[str, object], ...]
	evidence_refs: tuple[str, ...]
	limitations: tuple[str, ...]
	truncated: bool = False

	def as_dict(self) -> dict[str, object]:
		return {
			"as_of": self.as_of.isoformat(),
			"window_start": self.window_start.isoformat(),
			"window_days": self.window_days,
			"timezone": self.timezone_name,
			"changes": [dict(item) for item in self.changes],
			"temporal_patterns": [dict(item) for item in self.temporal_patterns],
			"associations": [dict(item) for item in self.associations],
			"evidence_refs": list(self.evidence_refs),
			"limitations": list(self.limitations),
			"methodology_version": "longitudinal-deterministic-v1",
			"truncated": self.truncated,
		}


class LongitudinalAnalyzer:
	"""Transparent single-subject trend, temporal, and configured association analysis."""

	def __init__(
		self,
		*,
		value_scales: Mapping[str, Mapping[str, float]] | None = None,
		protective_factor_pairs: tuple[tuple[str, str], ...] = (),
		minimum_protective_correlation: float = 0.3,
	):
		scales: dict[str, dict[str, float]] = {}
		for key, values in (value_scales or {}).items():
			if not isinstance(key, str) or not key.strip() or not isinstance(values, Mapping):
				raise ValueError("value_scales must map observation keys to categorical scores")
			if not values or any(
				not isinstance(code, str) or not code.strip()
				or isinstance(score, bool) or not isinstance(score, (int, float))
				or not math.isfinite(score) or not 0 <= score <= 1
				for code, score in values.items()
			):
				raise ValueError("Each value scale must map codes to finite scores in [0, 1]")
			scales[key] = {code: float(score) for code, score in values.items()}
		if not isinstance(protective_factor_pairs, tuple) or any(
			not isinstance(pair, tuple) or len(pair) != 2
			or any(not isinstance(key, str) or not key.strip() for key in pair)
			for pair in protective_factor_pairs
		):
			raise ValueError("protective_factor_pairs must contain (factor_key, outcome_key) pairs")
		if len(set(protective_factor_pairs)) != len(protective_factor_pairs):
			raise ValueError("protective_factor_pairs must be unique")
		if len(protective_factor_pairs) > _MAX_ANALYSIS_GROUPS:
			raise ValueError("At most 100 protective_factor_pairs may be configured")
		if (
			isinstance(minimum_protective_correlation, bool)
			or not isinstance(minimum_protective_correlation, (int, float))
			or not math.isfinite(minimum_protective_correlation)
			or not 0 < minimum_protective_correlation <= 1
		):
			raise ValueError("minimum_protective_correlation must be in (0, 1]")
		self.value_scales = scales
		self.protective_factor_pairs = protective_factor_pairs
		self.minimum_protective_correlation = float(minimum_protective_correlation)

	def analyze(
		self,
		observations: tuple[StateObservation, ...],
		*,
		as_of: datetime,
		window_days: int = 30,
		timezone_name: str = "UTC",
	) -> LongitudinalAnalysisReport:
		if not isinstance(observations, tuple) or any(
			not isinstance(item, StateObservation) for item in observations
		):
			raise TypeError("observations must be a tuple of StateObservation values")
		if isinstance(window_days, bool) or not isinstance(window_days, int) or not 1 <= window_days <= 365:
			raise ValueError("window_days must be between 1 and 365")
		if not isinstance(as_of, datetime) or as_of.tzinfo is None or as_of.utcoffset() is None:
			raise ValueError("as_of must be timezone-aware")
		if not isinstance(timezone_name, str) or not timezone_name.strip():
			raise ValueError("timezone_name must be an IANA timezone")
		try:
			local_zone = ZoneInfo(timezone_name)
		except (ZoneInfoNotFoundError, ValueError) as error:
			raise ValueError("timezone_name must be a supported IANA timezone") from error
		end = as_of.astimezone(timezone.utc)
		start = end - timedelta(days=window_days)
		current_time = datetime.now(timezone.utc)
		items = tuple(sorted(
			(
				item for item in observations
				if start <= item.observed_at <= end
				and (item.expires_at is None or item.expires_at > current_time)
			),
			key=lambda item: (
				item.key, item.evidence_class.value, item.observed_at,
				item.recorded_at, item.observation_id,
			),
		))
		groups: dict[tuple[str, EvidenceClass], list[StateObservation]] = defaultdict(list)
		for item in items:
			groups[(item.key, item.evidence_class)].append(item)

		ordered_groups = sorted(
			groups.items(), key=lambda pair: (pair[0][0], pair[0][1].value),
		)
		truncated = len(ordered_groups) > _MAX_ANALYSIS_GROUPS
		changes: list[dict[str, object]] = []
		for (key, evidence_class), series in ordered_groups[:_MAX_ANALYSIS_GROUPS]:
			scale = self.value_scales.get(key)
			if scale is None:
				transitions = [
					(previous, current)
					for previous, current in zip(series, series[1:])
					if previous.value_code != current.value_code
				]
				if transitions:
					previous, current = transitions[-1]
					changes.append({
						"kind": "category_transition",
						"key": key,
						"evidence_class": evidence_class.value,
						"from_value": previous.value_code,
						"to_value": current.value_code,
						"evidence_refs": [previous.observation_id, current.observation_id],
					})
				continue
			daily_scores: dict[date, list[tuple[float, StateObservation]]] = defaultdict(list)
			for item in series:
				score = scale.get(item.value_code)
				if score is not None:
					daily_scores[item.observed_at.astimezone(local_zone).date()].append((score, item))
			days = sorted(daily_scores)
			if len(days) < _MINIMUM_TREND_DAYS:
				continue
			segment_size = max(1, len(days) // 3)
			first_days = days[:segment_size]
			last_days = days[-segment_size:]
			first_mean = _mean_daily_scores(first_days, daily_scores)
			last_mean = _mean_daily_scores(last_days, daily_scores)
			change = last_mean - first_mean
			direction = (
				"increasing" if change > 1e-9 else
				"decreasing" if change < -1e-9 else "stable"
			)
			support = _bounded_refs(
				item.observation_id
				for day in (*first_days, *last_days)
				for _, item in daily_scores[day]
			)
			changes.append({
				"kind": "scaled_trend",
				"key": key,
				"evidence_class": evidence_class.value,
				"direction": direction,
				"first_segment_mean": round(first_mean, 4),
				"last_segment_mean": round(last_mean, 4),
				"change": round(change, 4),
				"observation_days": len(days),
				"evidence_refs": list(support),
			})

		temporal_patterns = self._temporal_patterns(items, local_zone)
		associations, association_truncated = self._associations(items, local_zone)
		truncated = truncated or association_truncated
		evidence = _bounded_refs(
			reference
			for group in (*changes, *temporal_patterns, *associations)
			for reference in group.get("evidence_refs", ())
		)
		return LongitudinalAnalysisReport(
			as_of=end,
			window_start=start,
			window_days=window_days,
			timezone_name=timezone_name,
			changes=tuple(changes),
			temporal_patterns=tuple(temporal_patterns),
			associations=tuple(associations),
			evidence_refs=evidence,
			truncated=truncated,
			limitations=(
				"Results are descriptive summaries, not diagnoses or proof of causation.",
				"Unscaled categories are not ranked as better or worse.",
				"Configured correlations are exploratory, not clinically validated or significance-tested.",
				"Temporal patterns depend on the supplied IANA timezone and may reflect incomplete reporting.",
			),
		)

	def _temporal_patterns(
		self, observations: tuple[StateObservation, ...], local_zone: ZoneInfo,
	) -> list[dict[str, object]]:
		groups: dict[tuple[str, EvidenceClass], list[StateObservation]] = defaultdict(list)
		for item in observations:
			groups[(item.key, item.evidence_class)].append(item)
		results = []
		for (key, evidence_class), series in sorted(
			groups.items(), key=lambda pair: (pair[0][0], pair[0][1].value),
		)[:_MAX_ANALYSIS_GROUPS]:
			if len({
				item.observed_at.astimezone(local_zone).date() for item in series
			}) < _MINIMUM_TREND_DAYS:
				continue
			weekdays: dict[str, int] = defaultdict(int)
			day_parts: dict[str, int] = defaultdict(int)
			for item in series:
				local_time = item.observed_at.astimezone(local_zone)
				weekdays[local_time.strftime("%A").lower()] += 1
				hour = local_time.hour
				part = (
					"night" if hour >= 22 or hour < 5 else
					"morning" if hour < 12 else
					"afternoon" if hour < 18 else "evening"
				)
				day_parts[part] += 1
			results.append({
				"key": key,
				"evidence_class": evidence_class.value,
				"observation_count": len(series),
				"weekday_counts": dict(sorted(weekdays.items())),
				"day_part_counts": dict(sorted(day_parts.items())),
				"evidence_refs": list(_bounded_refs(item.observation_id for item in series)),
			})
		return results

	def _associations(
		self, observations: tuple[StateObservation, ...], local_zone: ZoneInfo,
	) -> tuple[list[dict[str, object]], bool]:
		daily: dict[
			tuple[str, EvidenceClass], dict[date, list[tuple[float, StateObservation]]]
		] = defaultdict(lambda: defaultdict(list))
		for item in observations:
			score = self.value_scales.get(item.key, {}).get(item.value_code)
			if score is not None:
				day = item.observed_at.astimezone(local_zone).date()
				daily[(item.key, item.evidence_class)][day].append((score, item))
		results = []
		for factor_key, outcome_key in self.protective_factor_pairs:
			for factor_class in EvidenceClass:
				for outcome_class in EvidenceClass:
					factor_days = daily.get((factor_key, factor_class), {})
					outcome_days = daily.get((outcome_key, outcome_class), {})
					common_days = sorted(set(factor_days).intersection(outcome_days))
					if len(common_days) < _MINIMUM_ASSOCIATION_DAYS:
						continue
					factor_scores = [
						fsum(score for score, _ in factor_days[day]) / len(factor_days[day])
						for day in common_days
					]
					outcome_scores = [
						fsum(score for score, _ in outcome_days[day]) / len(outcome_days[day])
						for day in common_days
					]
					correlation = _pearson(factor_scores, outcome_scores)
					if correlation is None:
						continue
					relationship = (
						"positive_correlation"
						if correlation >= self.minimum_protective_correlation else
						"negative_correlation"
						if correlation <= -self.minimum_protective_correlation else
						"weak_or_mixed_correlation"
					)
					evidence = _bounded_refs(
						item.observation_id
						for day in common_days
						for _, item in (*factor_days[day], *outcome_days[day])
					)
					if len(results) >= _MAX_ANALYSIS_GROUPS:
						return results, True
					results.append({
						"factor_key": factor_key,
						"outcome_key": outcome_key,
						"factor_evidence_class": factor_class.value,
						"outcome_evidence_class": outcome_class.value,
						"relationship": relationship,
						"correlation": round(correlation, 4),
						"paired_days": len(common_days),
						"evidence_refs": list(evidence),
						"limitations": [
							"Correlation is exploratory and does not establish protection, causation, or direction.",
							"No confidence interval, significance test, or multiple-comparison correction is applied.",
							"Configured score scales must be reviewed so higher values have the intended meaning.",
						],
					})
		return results, False


def _mean_daily_scores(days, daily_scores) -> float:
	daily_means = [
		fsum(score for score, _ in daily_scores[day]) / len(daily_scores[day])
		for day in days
	]
	return fsum(daily_means) / len(daily_means)


def _pearson(left: list[float], right: list[float]) -> float | None:
	left_mean = fsum(left) / len(left)
	right_mean = fsum(right) / len(right)
	left_variance = fsum((value - left_mean) ** 2 for value in left)
	right_variance = fsum((value - right_mean) ** 2 for value in right)
	if left_variance == 0 or right_variance == 0:
		return None
	covariance = fsum(
		(a - left_mean) * (b - right_mean) for a, b in zip(left, right)
	)
	return covariance / math.sqrt(left_variance * right_variance)


def _bounded_refs(values) -> tuple[str, ...]:
	return tuple(dict.fromkeys(value for value in values if isinstance(value, str)))[
		:_MAX_EVIDENCE_REFERENCES
	]


__all__ = ["LongitudinalAnalysisReport", "LongitudinalAnalyzer"]
