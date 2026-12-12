from __future__ import annotations

import logging
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any

from ...consent import verify_purpose_consent
from ...data.governance.retention import (
	DataRetentionPolicy,
	retention_expiry,
	validate_retention_policy,
)
from ...integration import TenantPrincipal, authorize_tenant
from ..models import (
	EngagementStatus,
	FeedbackType,
	RecommendationFeedback,
)
from ..services import RecommendationFeedbackService, RecommendationRepository
from .candidates import CandidateGenerator
from .context import ContextAggregator
from .contracts import (
	DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
	RECOMMENDATION_DISMISS_SCOPE,
	RECOMMENDATION_EXPLAIN_SCOPE,
	RECOMMENDATION_GENERATE_SCOPE,
	RECOMMENDATION_HISTORY_SCOPE,
	RECOMMENDATION_PREFERENCES_READ_SCOPE,
	RECOMMENDATION_PREFERENCES_WRITE_SCOPE,
	RECOMMENDATION_READ_SCOPE,
	ConsentVerifier,
	RankingConfiguration,
	RecommendationPolicy,
	RecommendationPolicyProvider,
	RecommendationPreferences,
	RecommendationRequest,
	SafetyAction,
	SafetyDirective,
	SafetyEscalationRouter,
	SafetyProvider,
)
from .interpretation import ContextInterpreter
from .ranking import ExplainableRanker, RankedCandidate, select_diverse

_LOGGER = logging.getLogger(__name__)
_PREFERENCE_RECORD = "recommendation_preferences"
_PREFERENCE_ID = "default"
_RECOMMENDATION_RECORD = "recommendation"
_DECISION_RECORD = "recommendation_decision"
_MAX_SAFETY_AGE = timedelta(minutes=5)


class RecommendationIntelligenceService:
	"""Coordinates existing pillar services without performing clinical inference."""

	def __init__(
		self, repository: RecommendationRepository, consent_verifier: ConsentVerifier,
		safety_provider: SafetyProvider | None, candidate_generator: CandidateGenerator,
		policy_provider: RecommendationPolicyProvider,
		ranking_configuration: RankingConfiguration,
		feedback_service: RecommendationFeedbackService,
		context_sources: tuple[Any, ...] = (), *,
		retention_policy: DataRetentionPolicy | None = None,
		escalation_router: SafetyEscalationRouter | None = None,
	):
		self.repository = repository
		self.consent_verifier = consent_verifier
		self.safety_provider = safety_provider
		self.candidate_generator = candidate_generator
		self.policy_provider = policy_provider
		self.ranking_configuration = ranking_configuration
		self.feedback_service = feedback_service
		self.escalation_router = escalation_router
		self.context_aggregator = ContextAggregator(consent_verifier, context_sources)
		validate_retention_policy(retention_policy)
		self.retention_policy = retention_policy
		self.interpreter = ContextInterpreter()
		self.ranker = ExplainableRanker(ranking_configuration)

	def generate(
		self, principal: TenantPrincipal, request: RecommendationRequest, *, refresh: bool = False,
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_GENERATE_SCOPE)
		if not isinstance(request, RecommendationRequest):
			raise ValueError("request must be a RecommendationRequest")
		policy = self._policy(principal.tenant_id)
		preferences = self._preferences_data(principal.tenant_id, request.subject_ref)
		context = self.context_aggregator.aggregate(principal, request, preferences, policy)
		directive = self._safety_directive(principal, request.subject_ref, context.facts)
		decision_id = str(uuid.uuid4())
		now = datetime.now(timezone.utc)
		if directive.action in {SafetyAction.WITHHOLD, SafetyAction.ESCALATE}:
			dispatch_ref = None
			if directive.action == SafetyAction.ESCALATE:
				if self.escalation_router is None:
					raise RuntimeError("A human escalation router is required for Safety escalation")
				try:
					dispatch_ref = self._opaque(
						self.escalation_router.route(
							principal, request.subject_ref,
							request_id=directive.decision_ref,
							decision_ref=directive.decision_ref,
						),
						"human escalation receipt",
					)
				except Exception as error:
					_LOGGER.exception("Recommendation Safety escalation dispatch failed")
					raise RuntimeError("Recommendation Safety escalation is unavailable") from error
			status = (
				"safety_withheld" if directive.action == SafetyAction.WITHHOLD
				else "safety_escalation_dispatched"
			)
			result = {
				"decision_id": decision_id,
				"status": status,
				"policy_version": self.ranking_configuration.version,
				"generated_at": now.isoformat(),
				"recommendations": [],
				"safety_directive": directive.to_dict(),
				"unavailable_context_sources": list(context.unavailable_sources),
				"dispatch_ref": dispatch_ref,
				"human_acknowledged": None,
			}
			self._store_decision(principal, request.subject_ref, result)
			return result

		batch = self.candidate_generator.generate(
			principal, context, preferences, policy,
		)
		eligible = self._apply_safety_and_constraints(
			batch.candidates, directive, policy, preferences,
		)
		excluded_refs = self._excluded_resource_refs(
			principal.tenant_id, request.subject_ref, policy,
			enabled=preferences.personalization_enabled or request.request_more,
		)
		without_repeats = tuple(
			item for item in eligible if item.resource_ref not in excluded_refs
		)
		repeated_count = len(eligible) - len(without_repeats)
		ranked = self.ranker.rank(without_repeats, context, request.focus_pillars)
		limit = min(request.limit or policy.max_recommendations, policy.max_recommendations)
		selected = select_diverse(
			ranked, limit=limit, max_per_pillar=policy.max_per_pillar,
		)
		interpreted = self.interpreter.interpret(context)
		recommendations = [
			self._serialize_candidate(item, interpreted, decision_id)
			for item in selected
		]
		status = "generated" if recommendations else "no_eligible_recommendations"
		result = {
			"decision_id": decision_id,
			"status": status,
			"policy_version": self.ranking_configuration.version,
			"generated_at": now.isoformat(),
			"recommendations": recommendations,
			"safety_directive": directive.to_dict(),
			"unavailable_context_sources": list(context.unavailable_sources),
			"unavailable_pillars": list(batch.unavailable_pillars),
			"skipped": list(batch.skipped),
			"repetition_filtered_count": repeated_count,
			"rejected_stale_or_unconsented_fact_count": context.rejected_fact_count,
			"context_provenance": list(context.provenance()),
			"refresh": refresh,
		}
		for item in recommendations:
			self.repository.create(
				principal.tenant_id, _RECOMMENDATION_RECORD,
				item["recommendation"]["recommendation_id"], request.subject_ref,
				item, actor_ref=principal.subject,
				expires_at=retention_expiry(
					self.retention_policy, "recommendation_artifacts", created_at=now),
			)
		self._store_decision(principal, request.subject_ref, result)
		return result

	def refresh(
		self, principal: TenantPrincipal, request: RecommendationRequest,
	) -> dict[str, Any]:
		return self.generate(principal, replace(request, request_more=True), refresh=True)

	def get(
		self, principal: TenantPrincipal, recommendation_id: str, subject_ref: str,
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_READ_SCOPE)
		record = self.repository.get(
			principal.tenant_id, _RECOMMENDATION_RECORD,
			self._opaque(recommendation_id, "recommendation_id"), owner_ref=self._opaque(subject_ref, "subject_ref"),
		)
		if record is None:
			raise ValueError("Recommendation not found")
		return record

	def explain(
		self, principal: TenantPrincipal, recommendation_id: str, subject_ref: str,
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_EXPLAIN_SCOPE)
		record = self.get(principal, recommendation_id, subject_ref)
		return {
			"recommendation_id": recommendation_id,
			"explanation": record["explanation"],
			"limitations": record["limitations"],
		}

	def history(
		self, principal: TenantPrincipal, subject_ref: str, *, limit: int = 50,
	) -> tuple[dict[str, Any], ...]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_HISTORY_SCOPE)
		if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
			raise ValueError("limit must be between 1 and 100")
		return self.repository.list(
			principal.tenant_id, _RECOMMENDATION_RECORD,
			owner_ref=self._opaque(subject_ref, "subject_ref"), limit=limit,
		)

	def preferences(
		self, principal: TenantPrincipal, subject_ref: str, consent_ref: str,
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_PREFERENCES_READ_SCOPE)
		self._verify_consent(principal.tenant_id, subject_ref, consent_ref)
		record = self.repository.get(
			principal.tenant_id, _PREFERENCE_RECORD, _PREFERENCE_ID, owner_ref=subject_ref,
		)
		return {
			"preferences": record["preferences"] if record else RecommendationPreferences().to_dict(),
			"record_version": record["record_version"] if record else None,
		}

	def save_preferences(
		self, principal: TenantPrincipal, subject_ref: str, consent_ref: str,
		data: dict[str, Any], expected_version: int | None = None,
	) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_PREFERENCES_WRITE_SCOPE)
		self._verify_consent(principal.tenant_id, subject_ref, consent_ref)
		preferences = RecommendationPreferences.from_dict(data)
		policy = self._policy(principal.tenant_id)
		if set(preferences.disabled_categories).difference(policy.enabled_categories):
			raise ValueError("disabled_categories contains a category not configured for this platform")
		payload = {"preferences": preferences.to_dict()}
		current = self.repository.get(
			principal.tenant_id, _PREFERENCE_RECORD, _PREFERENCE_ID, owner_ref=subject_ref,
		)
		expires_at = retention_expiry(
			self.retention_policy, "recommendation_artifacts")
		if current is None:
			if expected_version is not None:
				raise ValueError("expected_version must be omitted when creating preferences")
			record = self.repository.create(
				principal.tenant_id, _PREFERENCE_RECORD, _PREFERENCE_ID, subject_ref,
				payload, actor_ref=principal.subject, expires_at=expires_at,
			)
		else:
			if expected_version is None:
				raise ValueError("expected_version is required when updating preferences")
			record = self.repository.update(
				principal.tenant_id, _PREFERENCE_RECORD, _PREFERENCE_ID, payload,
				expected_version=expected_version, actor_ref=principal.subject,
				owner_ref=subject_ref, expires_at=expires_at,
			)
		return {"preferences": record["preferences"], "record_version": record["record_version"]}

	def feedback(
		self, principal: TenantPrincipal, subject_ref: str, consent_ref: str,
		data: dict[str, Any], *, dismissed: bool = False,
	) -> dict[str, Any]:
		if dismissed:
			authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_DISMISS_SCOPE)
		else:
			authorize_tenant(principal, principal.tenant_id, "recommendations:feedback:write")
		recommendation_id = self._opaque(data.get("recommendation_id"), "recommendation_id")
		self.get(principal, recommendation_id, subject_ref)
		if dismissed:
			feedback = RecommendationFeedback(
				feedback_id=str(uuid.uuid4()), recommendation_id=recommendation_id,
				user_reference=self._opaque(subject_ref, "subject_ref"),
				feedback_type=FeedbackType.DISMISSED,
				engagement_status=EngagementStatus.DISMISSED,
				user_reported_usefulness=None, user_reported_experience=None,
				feedback_timestamp=datetime.now(timezone.utc), consent_status=True,
			)
		else:
			values = dict(data)
			values.setdefault("user_reference", subject_ref)
			values.setdefault("feedback_id", str(uuid.uuid4()))
			values.setdefault("feedback_timestamp", datetime.now(timezone.utc).isoformat())
			values.setdefault("consent_status", True)
			feedback = RecommendationFeedback.from_dict(values)
			if feedback.recommendation_id != recommendation_id or feedback.user_reference != subject_ref:
				raise ValueError("Feedback must refer to the authorized subject and recommendation")
		stored = self.feedback_service.submit(
			principal, principal.tenant_id, consent_ref, feedback,
		)
		return stored

	def reset_history(
		self, principal: TenantPrincipal, subject_ref: str, consent_ref: str,
	) -> dict[str, int]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_HISTORY_SCOPE)
		self._verify_consent(principal.tenant_id, subject_ref, consent_ref)
		subject_ref = self._opaque(subject_ref, "subject_ref")
		deleted = 0
		for record_type in (_RECOMMENDATION_RECORD, _DECISION_RECORD, "recommendation_feedback"):
			while True:
				records = self.repository.list(
					principal.tenant_id, record_type, owner_ref=subject_ref, limit=500,
				)
				if not records:
					break
				deleted_page = 0
				for record in records:
					record_id = (
						record.get("recommendation", {}).get("recommendation_id")
						if record_type == _RECOMMENDATION_RECORD
						else record.get("feedback_id", record.get("decision_id"))
					)
					if record_id and self.repository.delete(
						principal.tenant_id, record_type, record_id,
						actor_ref=principal.subject, owner_ref=subject_ref,
					):
						deleted += 1
						deleted_page += 1
				if deleted_page == 0:
					raise RuntimeError("Recommendation history reset could not make progress")
		return {"deleted_records": deleted}

	def status(self, principal: TenantPrincipal) -> dict[str, Any]:
		authorize_tenant(principal, principal.tenant_id, RECOMMENDATION_READ_SCOPE)
		policy = self._policy(principal.tenant_id)
		return {
			"status": "available" if self.safety_provider is not None else "safety_adapter_required",
			"enabled_pillars": sorted(policy.enabled_pillars),
			"ranking_configuration_version": self.ranking_configuration.version,
			"configured_context_sources": [
				source.source_module for source in self.context_aggregator.sources
			],
			"safety_adapter_configured": self.safety_provider is not None,
			"escalation_router_configured": self.escalation_router is not None,
		}

	def _serialize_candidate(
		self, ranked: RankedCandidate, interpreted: Any, decision_id: str,
	) -> dict[str, Any]:
		candidate = ranked.candidate
		recommendation = candidate.recommendation.to_dict()
		recommendation["confidence"] = None
		recommendation["relevance_score"] = None
		focused = recommendation["pillar_id"] in interpreted.focus_pillars
		basis = interpreted.basis_for(
			ranked.matched_factors or (("focus",) if focused else ()),
		)
		explanation = {
			"why": (
				"Matches a user-selected recommendation pillar."
				if focused and not ranked.matched_factors
				else "Matches the supplied support focus or user-authorized preferences."
			),
			"matched_factors": list(ranked.matched_factors),
			"context_basis": list(basis),
			"source_module_types": sorted({item["source_module"] for item in basis}),
			"eligibility_conditions": list(recommendation["eligibility_requirements"]),
			"evidence_references": list(candidate.evidence_refs),
			"contextual_confidence": {"value": None, "status": "not_calibrated"},
			"professional_input_appropriate": recommendation["pillar_id"] == "REC-003",
		}
		limitations = [
			"factor_match_score is an uncalibrated matching heuristic, not a probability, clinical urgency, diagnosis, treatment, or effectiveness.",
			"Engagement and user-reported usefulness do not establish clinical benefit.",
		]
		return {
			"recommendation": recommendation,
			"resource_ref": candidate.resource_ref,
			"ranking": {
				"factor_match_score": ranked.factor_match_score,
				"method": "unweighted_factor_match_ratio_v1",
				"reported_support_match_score": ranked.reported_support_match_score,
				"matched_reported_support_factors": list(
					ranked.matched_reported_support_factors,
				),
				"ordering_method": "reported_need_goal_match_then_factor_match_v1",
				"configuration_version": ranked.configuration_version,
				"calibrated": False,
			},
			"priority_label": ranked.priority_label,
			"explanation": explanation,
			"limitations": limitations,
			"eligibility": {"eligible": True, "requirements": list(recommendation["eligibility_requirements"])},
			"decision_id": decision_id,
		}

	def _apply_safety_and_constraints(
		self, candidates: tuple[Any, ...], directive: SafetyDirective,
		policy: RecommendationPolicy, preferences: RecommendationPreferences,
	) -> tuple[Any, ...]:
		allowed = set(policy.enabled_pillars).difference(preferences.disabled_pillars)
		if directive.action == SafetyAction.RESTRICT:
			allowed.intersection_update(directive.allowed_pillars)
		blocked = set(directive.blocked_resource_refs)
		return tuple(
			candidate for candidate in candidates
			if candidate.recommendation.pillar_id in allowed
			and candidate.resource_ref not in blocked
			and candidate.recommendation.category_id in policy.enabled_categories
			and candidate.recommendation.category_id not in preferences.disabled_categories
		)

	def _excluded_resource_refs(
		self, tenant_id: str, subject_ref: str, policy: RecommendationPolicy, *, enabled: bool,
	) -> frozenset[str]:
		if not enabled or policy.repeat_window == 0:
			return frozenset()
		recent = self.repository.list(
			tenant_id, _RECOMMENDATION_RECORD, owner_ref=subject_ref,
			limit=min(policy.repeat_window, 500),
		)
		excluded = {item["resource_ref"] for item in recent if isinstance(item.get("resource_ref"), str)}
		if self.ranking_configuration.repeat_exclusion_days == 0:
			return frozenset(excluded)
		cutoff = datetime.now(timezone.utc) - timedelta(
			days=self.ranking_configuration.repeat_exclusion_days,
		)
		feedback_records = self.repository.list(
			tenant_id, "recommendation_feedback", owner_ref=subject_ref, limit=500,
		)
		for record in feedback_records:
			if record.get("feedback_type") not in {"dismissed", "not_relevant", "not_helpful"}:
				continue
			try:
				created = datetime.fromisoformat(record["feedback_timestamp"].replace("Z", "+00:00"))
			except (KeyError, TypeError, ValueError):
				continue
			if created.tzinfo is None or created.utcoffset() is None or created < cutoff:
				continue
			recommendation = self.repository.get(
				tenant_id, _RECOMMENDATION_RECORD, record["recommendation_id"],
				owner_ref=subject_ref,
			)
			if recommendation and isinstance(recommendation.get("resource_ref"), str):
				excluded.add(recommendation["resource_ref"])
		return frozenset(excluded)

	def _store_decision(
		self, principal: TenantPrincipal, subject_ref: str, result: dict[str, Any],
	) -> None:
		now = datetime.now(timezone.utc)
		record = {
			"decision_id": result["decision_id"],
			"status": result["status"],
			"recommendation_ids": [
				item["recommendation"]["recommendation_id"]
				for item in result.get("recommendations", [])
			],
			"policy_version": result["policy_version"],
			"generated_at": result["generated_at"],
			"safety_action": result.get("safety_directive", {}).get("action"),
			"dispatch_ref": result.get("dispatch_ref"),
		}
		self.repository.create(
			principal.tenant_id, _DECISION_RECORD, record["decision_id"], subject_ref,
			record, actor_ref=principal.subject,
			expires_at=retention_expiry(
				self.retention_policy, "recommendation_artifacts", created_at=now),
		)

	def _safety_directive(
		self, principal: TenantPrincipal, subject_ref: str, facts: tuple[Any, ...],
	) -> SafetyDirective:
		if self.safety_provider is None:
			raise RuntimeError("PAMHA-Safety adapter is required for recommendation generation")
		try:
			directive = self.safety_provider.evaluate(principal, subject_ref, facts)
		except Exception as error:
			_LOGGER.exception("PAMHA-Safety evaluation failed")
			raise RuntimeError("PAMHA-Safety evaluation is unavailable") from error
		if not isinstance(directive, SafetyDirective):
			raise RuntimeError("PAMHA-Safety returned an invalid decision")
		now = datetime.now(timezone.utc)
		if directive.checked_at > now or now - directive.checked_at > _MAX_SAFETY_AGE:
			raise RuntimeError("PAMHA-Safety decision is stale or future-dated")
		return directive

	def _policy(self, tenant_id: str) -> RecommendationPolicy:
		policy = self.policy_provider.for_tenant(tenant_id)
		if not isinstance(policy, RecommendationPolicy) or policy.tenant_id != tenant_id:
			raise RuntimeError("Recommendation policy provider returned an invalid tenant policy")
		if policy.enabled_categories.difference(self.candidate_generator.registry.categories):
			raise RuntimeError("Recommendation policy contains categories outside the taxonomy")
		return policy

	def _preferences_data(self, tenant_id: str, subject_ref: str) -> RecommendationPreferences:
		record = self.repository.get(
			tenant_id, _PREFERENCE_RECORD, _PREFERENCE_ID, owner_ref=subject_ref,
		)
		if record is None:
			return RecommendationPreferences()
		return RecommendationPreferences.from_dict(record["preferences"])

	def _verify_consent(self, tenant_id: str, subject_ref: str, consent_ref: str) -> None:
		try:
			authorized = verify_purpose_consent(
				self.consent_verifier,
				tenant_id,
				self._opaque(subject_ref, "subject_ref"),
				self._opaque(consent_ref, "consent_ref"),
				DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
			)
		except Exception as error:
			_LOGGER.exception("Recommendation consent verification failed")
			raise RuntimeError("Recommendation consent status could not be verified") from error
		if not authorized:
			raise PermissionError("Recommendation personalization consent is required")

	@staticmethod
	def _opaque(value: Any, name: str) -> str:
		if not isinstance(value, str) or not value.strip() or len(value) > 160:
			raise ValueError(f"{name} must be a non-empty opaque reference")
		return value
