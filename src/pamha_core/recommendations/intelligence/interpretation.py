from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar

from .context import AggregatedContext


@dataclass(frozen=True)
class InterpretedContext:
	directly_reported_keys: tuple[str, ...]
	preference_keys: tuple[str, ...]
	observed_keys: tuple[str, ...]
	inferred_keys: tuple[str, ...]
	evidence_keys: tuple[str, ...]
	focus_pillars: tuple[str, ...]
	facts: tuple[dict[str, Any], ...]

	def basis_for(self, matched_factors: tuple[str, ...]) -> tuple[dict[str, str], ...]:
		matching_keys = {
			"language": "language", "geography": "geography",
			"format": "format", "need": "need", "interest": "interest", "goal": "goal",
			"focus": "focus_pillar",
		}
		keys = {matching_keys[factor] for factor in matched_factors}
		return tuple(
			dict(fact) for fact in self.facts if fact["key"] in keys
		)


class ContextInterpreter:
	"""Classifies provided signals without diagnosing or creating new signals."""

	_CLASSIFICATIONS: ClassVar[dict[str, str]] = {
		"direct_report": "directly_reported_keys",
		"user_preference": "preference_keys",
		"observed": "observed_keys",
		"inferred": "inferred_keys",
		"professional_evidence": "evidence_keys",
	}

	def interpret(self, context: AggregatedContext) -> InterpretedContext:
		classified: dict[str, set[str]] = {
			name: set() for name in self._CLASSIFICATIONS.values()
		}
		for fact in context.facts:
			field = self._CLASSIFICATIONS[fact.classification]
			classified[field].add(fact.key)
		return InterpretedContext(
			directly_reported_keys=tuple(sorted(classified["directly_reported_keys"])),
			preference_keys=tuple(sorted(classified["preference_keys"])),
			observed_keys=tuple(sorted(classified["observed_keys"])),
			inferred_keys=tuple(sorted(classified["inferred_keys"])),
			evidence_keys=tuple(sorted(classified["evidence_keys"])),
			focus_pillars=context.values("focus_pillar"),
			facts=tuple(context.provenance()),
		)
