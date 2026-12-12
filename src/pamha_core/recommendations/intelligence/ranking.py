from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .candidates import Candidate
from .context import AggregatedContext
from .contracts import RankingConfiguration

_DIRECT_REPORT = frozenset({"direct_report"})


@dataclass(frozen=True)
class RankedCandidate:
	candidate: Candidate
	factor_match_score: float
	reported_support_match_score: float | None
	matched_reported_support_factors: tuple[str, ...]
	configuration_version: str
	matched_factors: tuple[str, ...]
	priority_label: str


class ExplainableRanker:
	"""Deterministic, unweighted factor matching; scores are not calibrated probabilities."""

	def __init__(self, configuration: RankingConfiguration):
		self.configuration = configuration

	@classmethod
	def from_json(cls, path: str | Path) -> ExplainableRanker:
		try:
			payload = json.loads(Path(path).read_text(encoding="utf-8"))
		except (OSError, json.JSONDecodeError) as error:
			raise ValueError("Unable to load ranking configuration") from error
		return cls(RankingConfiguration.from_dict(payload))

	def rank(
		self, candidates: tuple[Candidate, ...], context: AggregatedContext,
		focus_pillars: tuple[str, ...],
	) -> tuple[RankedCandidate, ...]:
		ranked: list[RankedCandidate] = []
		for candidate in candidates:
			matched: list[str] = []
			available = 0
			for factor in self.configuration.factors:
				matches = self._factor_match(factor, candidate, context)
				if matches is None:
					continue
				available += 1
				if matches:
					matched.append(factor)
			reported_support_factors: list[str] = []
			reported_support_available = 0
			for factor in ("need", "goal"):
				values = context.values_for(factor, _DIRECT_REPORT)
				if not values:
					continue
				reported_support_available += 1
				terms = set().union(*(self._terms(value) for value in values))
				if terms.intersection(candidate.match_terms):
					reported_support_factors.append(factor)
			reported_support_match_score = (
				len(reported_support_factors) / reported_support_available
				if reported_support_available else None
			)
			focused = candidate.recommendation.pillar_id in focus_pillars
			if not matched and not focused:
				continue
			factor_match_score = len(matched) / available if available else 0.0
			priority = (
				"high_relevance"
				if factor_match_score >= self.configuration.high_relevance_threshold and matched
				else "relevant" if matched else "routine"
			)
			ranked.append(RankedCandidate(
				candidate=candidate,
				factor_match_score=factor_match_score,
				reported_support_match_score=reported_support_match_score,
				matched_reported_support_factors=tuple(reported_support_factors),
				configuration_version=self.configuration.version,
				matched_factors=tuple(matched),
				priority_label=priority,
			))
		return tuple(sorted(
			ranked,
			key=lambda item: (
				-(item.reported_support_match_score or 0.0),
				-item.factor_match_score, -len(item.matched_factors),
				item.candidate.recommendation.pillar_id,
				item.candidate.resource_ref.casefold(),
			),
		))

	@staticmethod
	def _factor_match(
		factor: str, candidate: Candidate, context: AggregatedContext,
	) -> bool | None:
		if factor in {"need", "interest", "goal"}:
			values = context.values(factor)
			if not values:
				return None
			terms = set().union(*(ExplainableRanker._terms(value) for value in values))
			return bool(terms.intersection(candidate.match_terms))
		if factor == "language":
			values = context.values("language")
			if not values or candidate.language is None:
				return None
			return candidate.language.casefold() in {item.casefold() for item in values}
		if factor == "geography":
			values = context.values("geography")
			if not values or not candidate.geographies:
				return None
			return bool({item.casefold() for item in values}.intersection(
				item.casefold() for item in candidate.geographies
			))
		if factor == "format":
			values = context.values("format")
			if not values or not candidate.formats:
				return None
			return bool({item.casefold() for item in values}.intersection(
				item.casefold() for item in candidate.formats
			))
		raise ValueError(f"Unsupported ranking factor: {factor}")

	@staticmethod
	def _terms(value: str) -> frozenset[str]:
		return frozenset(re.findall(r"[a-z0-9]+", value.casefold()))


def load_ranking_configuration(path: str | Path) -> RankingConfiguration:
	try:
		payload: Any = json.loads(Path(path).read_text(encoding="utf-8"))
	except (OSError, json.JSONDecodeError) as error:
		raise ValueError("Unable to load ranking configuration") from error
	return RankingConfiguration.from_dict(payload)


def select_diverse(
	ranked: tuple[RankedCandidate, ...], *, limit: int, max_per_pillar: int,
) -> tuple[RankedCandidate, ...]:
	selected: list[RankedCandidate] = []
	seen_resources: set[str] = set()
	counts: dict[str, int] = {}
	for item in ranked:
		resource_ref = item.candidate.resource_ref
		if resource_ref in seen_resources:
			continue
		seen_resources.add(resource_ref)
		pillar = item.candidate.recommendation.pillar_id
		if counts.get(pillar, 0) >= max_per_pillar:
			continue
		selected.append(item)
		counts[pillar] = counts.get(pillar, 0) + 1
		if len(selected) >= limit:
			break
	return tuple(selected)
