from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from ...consent import verify_purpose_consent
from ...integration import TenantPrincipal
from .contracts import (
	DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
	ConsentVerifier,
	ContextFact,
	ContextSource,
	RecommendationPolicy,
	RecommendationPreferences,
	RecommendationRequest,
)

_LOGGER = logging.getLogger(__name__)
_OPTIONAL_SOURCES = frozenset({
	"pamha_insights", "pamha_score", "pamha_memory", "pamha_knowledge",
})


@dataclass(frozen=True)
class AggregatedContext:
	subject_ref: str
	consent_ref: str
	facts: tuple[ContextFact, ...]
	unavailable_sources: tuple[str, ...]
	rejected_fact_count: int

	def values(self, key: str) -> tuple[str, ...]:
		return tuple(dict.fromkeys(
			value for fact in self.facts if fact.key == key for value in fact.value_codes
		))

	def values_for(self, key: str, classifications: frozenset[str]) -> tuple[str, ...]:
		return tuple(dict.fromkeys(
			value for fact in self.facts
			if fact.key == key and fact.classification in classifications
			for value in fact.value_codes
		))

	def age(self) -> int | None:
		values = self.values("age")
		return int(values[0]) if values else None

	def provenance(self) -> tuple[dict[str, str], ...]:
		return tuple(fact.provenance() for fact in self.facts)


class ContextAggregationError(RuntimeError):
	pass


class ContextAggregator:
	def __init__(
		self, consent_verifier: ConsentVerifier,
		sources: tuple[ContextSource, ...] = (),
	):
		self.consent_verifier = consent_verifier
		self.sources = sources
		source_ids = [source.source_module for source in sources]
		if len(source_ids) != len(set(source_ids)):
			raise ValueError("Context source modules must be unique")
		if any(source_id not in _OPTIONAL_SOURCES for source_id in source_ids):
			raise ValueError("Only supported optional PAMHA context sources may be registered")

	def aggregate(
		self, principal: TenantPrincipal, request: RecommendationRequest,
		preferences: RecommendationPreferences, policy: RecommendationPolicy,
	) -> AggregatedContext:
		try:
			authorized = verify_purpose_consent(
				self.consent_verifier,
				principal.tenant_id,
				request.subject_ref,
				request.consent_ref,
				DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
			)
		except Exception as error:
			_LOGGER.exception("Recommendation consent verification failed")
			raise ContextAggregationError("Consent status could not be verified") from error
		if not authorized:
			raise PermissionError("Recommendation personalization consent is required")

		if any(
			fact.source_module not in {"platform", "user"}
			or (fact.source_module == "user" and fact.classification != "direct_report")
			or (fact.source_module == "platform" and fact.classification not in {
				"direct_report", "user_preference",
			})
			for fact in request.facts
		):
			raise ValueError("Request facts must use platform/user provenance; module facts require a trusted adapter")
		facts = list(request.facts)
		now = datetime.now(timezone.utc)
		unavailable: list[str] = []
		rejected = 0
		if preferences.personalization_enabled:
			for source in self.sources:
				try:
					source_facts = source.facts_for(
						principal, request.subject_ref, request.consent_ref,
					)
					if not isinstance(source_facts, tuple) or any(
						not isinstance(fact, ContextFact) for fact in source_facts
					):
						raise ValueError("Context source returned an invalid response")
					if any(fact.source_module != source.source_module for fact in source_facts):
						raise ValueError("Context source returned facts with mismatched provenance")
					facts.extend(source_facts)
				except Exception:
					_LOGGER.exception(
						"Optional recommendation context source %s is unavailable",
						source.source_module,
					)
					unavailable.append(source.source_module)

		if preferences.personalization_enabled:
			facts.extend(self._preference_facts(request, preferences, now))
		accepted: list[ContextFact] = []
		max_age = timedelta(days=policy.context_max_age_days)
		for fact in facts:
			if fact.consent_ref != request.consent_ref:
				rejected += 1
				continue
			age = now - fact.observed_at
			if age < timedelta(0) or age > max_age:
				rejected += 1
				continue
			accepted.append(fact)

		identifiers = [fact.fact_id for fact in accepted]
		if len(identifiers) != len(set(identifiers)):
			raise ValueError("Context fact identifiers must be unique across sources")
		return AggregatedContext(
			subject_ref=request.subject_ref,
			consent_ref=request.consent_ref,
			facts=tuple(accepted),
			unavailable_sources=tuple(sorted(unavailable)),
			rejected_fact_count=rejected,
		)

	@staticmethod
	def _preference_facts(
		request: RecommendationRequest, preferences: RecommendationPreferences,
		now: datetime,
	) -> tuple[ContextFact, ...]:
		facts: list[ContextFact] = []
		for key, values in (
			("interest", preferences.interests),
			("goal", preferences.goals),
			("language", (preferences.language,) if preferences.language else ()),
			("geography", (preferences.geography,) if preferences.geography else ()),
		):
			if values:
				facts.append(ContextFact(
					fact_id=f"preference:{key}:stored",
					key=key, values=tuple(values), source_module="platform",
					classification="user_preference", source_ref="recommendation_preferences",
					observed_at=now, consent_ref=request.consent_ref,
				))
		if request.focus_pillars:
			facts.append(ContextFact(
				fact_id=f"request:focus:{request.subject_ref}",
				key="focus_pillar", values=request.focus_pillars,
				source_module="user", classification="direct_report",
				source_ref="recommendation_request", observed_at=now,
				consent_ref=request.consent_ref,
			))
		return tuple(facts)
