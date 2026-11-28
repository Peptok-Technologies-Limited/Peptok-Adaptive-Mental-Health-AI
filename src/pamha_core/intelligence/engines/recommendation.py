from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from typing import Any

from ...recommendations.intelligence.contracts import (
	DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
	RECOMMENDATION_GENERATE_SCOPE,
	RecommendationRequest,
)
from ...recommendations.intelligence.engine import RecommendationIntelligenceService
from ...safety import HostSafetyEscalationRouter
from ..api import EngineOperation
from ..contracts import (
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

ENGINE_ID = "recommendation"
ROUTE = "/v1/engines/recommendation/recommendations"
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_LOGGER = logging.getLogger(__name__)


class RecommendationIntelligenceEngine:
	"""Engine contract adapter over the existing recommendation service."""

	def __init__(
		self,
		service: RecommendationIntelligenceService,
		escalation_router: HostSafetyEscalationRouter | None = None,
	):
		if escalation_router is not None and not callable(
			getattr(escalation_router, "route", None)
		):
			raise ValueError("escalation_router must implement route")
		self.service = service
		self.escalation_router = escalation_router

	def generate(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION:
			raise PermissionError("Recommendations require purpose-specific consent")
		authorize_engine_context(
			context, RECOMMENDATION_GENERATE_SCOPE, self.service.consent_verifier,
		)
		if context.subject_ref is None or context.consent_ref is None:
			raise ValueError("Recommendations require a subject and consent reference")
		if set(data) - {"facts", "focus_pillars", "limit", "request_more"}:
			raise ValueError("Unsupported recommendation request fields")
		facts = data.get("facts", [])
		if not isinstance(facts, list):
			raise TypeError("facts must be an array")
		authorized_facts = []
		for fact in facts:
			if not isinstance(fact, dict):
				raise TypeError("Each recommendation fact must be an object")
			if "consent_ref" in fact and fact["consent_ref"] != context.consent_ref:
				raise ValueError("Fact consent_ref must match the authenticated request")
			authorized_facts.append({**fact, "consent_ref": context.consent_ref})
		request = RecommendationRequest.from_dict({
			**dict(data),
			"facts": authorized_facts,
			"subject_ref": context.subject_ref,
			"consent_ref": context.consent_ref,
		})
		result = self.service.generate(context.principal, request)
		status = result.get("status")
		if status == "safety_escalation_required":
			return self._route_escalation(context, result)
		if status == "safety_withheld":
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.WITHHELD,
				result={},
				limitations=(
					"Ordinary recommendations were withheld by the safety decision.",
				),
			)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=(
				EngineResponseStatus.COMPLETED
				if status == "generated"
				else EngineResponseStatus.INSUFFICIENT_EVIDENCE
			),
			result=result,
			limitations=(
				"Recommendation relevance is heuristic, not clinical suitability or effectiveness.",
				"Recommendations do not diagnose or prescribe treatment.",
			),
		)

	def _route_escalation(
		self,
		context: EngineRequestContext,
		result: Mapping[str, Any],
	) -> EngineResponse:
		limitations = (
			"Ordinary recommendations were withheld by the safety decision.",
			"Host routing does not confirm human acknowledgement or response.",
		)
		directive = result.get("safety_directive")
		decision_ref = directive.get("decision_ref") if isinstance(directive, Mapping) else None
		if (
			self.escalation_router is None
			or context.subject_ref is None
			or not isinstance(decision_ref, str)
			or not _REFERENCE.fullmatch(decision_ref)
		):
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.UNAVAILABLE,
				result={},
				uncertainty="A safety escalation was required, but a valid host routing path is unavailable.",
				limitations=limitations,
			)
		try:
			handoff_ref = self.escalation_router.route(
				context.principal,
				context.subject_ref,
				request_id=context.request_id,
				decision_ref=decision_ref,
			)
		except Exception:
			_LOGGER.exception("Host safety escalation routing failed")
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.UNAVAILABLE,
				result={},
				uncertainty="The required host safety escalation could not be routed.",
				limitations=limitations,
			)
		if not isinstance(handoff_ref, str) or not _REFERENCE.fullmatch(handoff_ref):
			_LOGGER.error("Host safety escalation router returned an invalid receipt")
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.UNAVAILABLE,
				result={},
				uncertainty="The required host safety escalation returned an invalid receipt.",
				limitations=limitations,
			)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={
				"status": "safety_escalation_routed",
				"handoff_ref": handoff_ref,
			},
			limitations=limitations,
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		return (
			EngineOperation(
				path=ROUTE,
				engine_id=ENGINE_ID,
				required_scope=RECOMMENDATION_GENERATE_SCOPE,
				purpose=DATA_PURPOSE_RECOMMENDATION_PERSONALIZATION,
				handler=self.generate,
				consent_verifier=self.service.consent_verifier,
				request_data_schema={
					"type": "object",
					"properties": {
						"facts": {
							"type": "array",
							"items": {
								"type": "object",
								"required": [
									"fact_id", "key", "values", "source_module",
									"classification", "source_ref", "observed_at",
									"consent_ref",
								],
								"properties": {
									"fact_id": {"type": "string"},
									"key": {"type": "string"},
									"values": {
										"type": "array",
										"items": {"type": "string"},
									},
									"source_module": {"type": "string"},
									"classification": {"type": "string"},
									"source_ref": {"type": "string"},
									"observed_at": {"type": "string", "format": "date-time"},
									"consent_ref": {"type": "string"},
									"purpose": {"type": "string"},
								},
								"additionalProperties": False,
							},
						},
						"focus_pillars": {
							"type": "array",
							"uniqueItems": True,
							"items": {
								"type": "string",
								"enum": ["REC-001", "REC-002", "REC-003", "REC-004"],
							},
						},
						"limit": {"type": "integer", "minimum": 1, "maximum": 50},
						"request_more": {"type": "boolean"},
					},
					"additionalProperties": False,
				},
			),
		)


__all__ = ["ENGINE_ID", "ROUTE", "RecommendationIntelligenceEngine"]
