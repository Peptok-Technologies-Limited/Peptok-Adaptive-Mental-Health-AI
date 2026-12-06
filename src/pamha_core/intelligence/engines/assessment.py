from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from ...assessment_instruments import AssessmentInstrumentUnavailable
from ...integration import (
	ASSESSMENT_SUBMIT_SCOPE,
	AssessmentRequest,
	AssessmentService,
)
from ..api import EngineOperation
from ..contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

ENGINE_ID = "assessment"
ROUTE = "/v1/engines/assessment/assessments"
DATA_PURPOSE_ASSESSMENT = "pamha.assessment"
_MAX_ASSESSMENT_FIELDS = 100


class AssessmentIntelligenceEngine:
	"""Authenticated boundary around the existing structured assessment service."""

	def __init__(
		self,
		service: AssessmentService,
		consent_verifier: EngineConsentVerifier,
	):
		self.service = service
		self.consent_verifier = consent_verifier

	def assess(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if context.purpose != DATA_PURPOSE_ASSESSMENT:
			raise PermissionError("Assessment requires purpose-specific consent")
		authorize_engine_context(
			context, ASSESSMENT_SUBMIT_SCOPE, self.consent_verifier,
		)
		if context.subject_ref is None or context.consent_ref is None:
			raise ValueError("Assessment requires a subject and consent reference")
		required_fields = {"observed_at", "capabilities", "signals"}
		optional_fields = {"instrument_id", "instrument_version"}
		if not required_fields.issubset(data) or set(data) - required_fields - optional_fields:
			raise ValueError("Assessment data fields do not match contract v1")
		observed_at = data["observed_at"]
		if isinstance(observed_at, str):
			try:
				observed_at = datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
			except ValueError as error:
				raise ValueError("observed_at must be a timezone-aware timestamp") from error
		request = AssessmentRequest(
			subject_ref=context.subject_ref,
			observed_at=observed_at,
			capabilities=tuple(data["capabilities"]),
			signals=data["signals"],
			instrument_id=data.get("instrument_id"),
			instrument_version=data.get("instrument_version"),
		)
		try:
			result = self.service.assess(context.principal, context.tenant_id, request)
		except AssessmentInstrumentUnavailable:
			return EngineResponse(
				engine_id=ENGINE_ID,
				request_id=context.request_id,
				status=EngineResponseStatus.UNAVAILABLE,
				result={},
				uncertainty="Approved assessment instrument configuration is unavailable.",
				limitations=("No assessment score is returned unless current approval is verified.",),
			)
		return EngineResponse(
			engine_id=ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={
				"assessment_id": result.assessment_id,
				"subject_ref": result.subject_ref,
				"generated_at": result.generated_at.isoformat(),
				"outputs": [{
					"capability": output.capability,
					"value": output.value,
					"explanations": list(output.explanations),
					"confidence": output.confidence,
					"safety_flags": list(output.safety_flags),
				} for output in result.outputs],
			},
			limitations=(
				"Assessment output is limited to the configured processor and instrument.",
				"No score or flag is a diagnosis; interpretation requires separate instrument-specific validation and qualified review.",
			),
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		return (
			EngineOperation(
				path=ROUTE,
				engine_id=ENGINE_ID,
				required_scope=ASSESSMENT_SUBMIT_SCOPE,
				purpose=DATA_PURPOSE_ASSESSMENT,
				handler=self.assess,
				consent_verifier=self.consent_verifier,
				request_data_schema={
					"type": "object",
					"required": ["observed_at", "capabilities", "signals"],
					"properties": {
						"observed_at": {"type": "string", "format": "date-time"},
						"capabilities": {
							"type": "array",
							"maxItems": _MAX_ASSESSMENT_FIELDS,
							"uniqueItems": True,
							"items": {"type": "string", "minLength": 1},
						},
						"signals": {
							"type": "object",
							"maxProperties": _MAX_ASSESSMENT_FIELDS,
						},
						"instrument_id": {
							"type": "string",
							"pattern": "^[A-Za-z][A-Za-z0-9_.:-]{0,63}$",
						},
						"instrument_version": {
							"type": "string",
							"pattern": "^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$",
						},
					},
					"additionalProperties": False,
				},
			),
		)


__all__ = [
	"DATA_PURPOSE_ASSESSMENT",
	"ENGINE_ID",
	"ROUTE",
	"AssessmentIntelligenceEngine",
]
