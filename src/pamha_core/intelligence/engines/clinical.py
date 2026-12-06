from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ...consent import ConsentVerificationUnavailable
from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

CLINICAL_REVIEW_SCOPE = "clinical:review"
CLINICAL_REVIEW_PURPOSE = "clinical_intelligence_review"
VERIFIED_CLINICAL_ROLE = "clinical_professional"
CLINICAL_ENGINE_ID = "clinical_intelligence"
CLINICAL_OPERATION_PATH = "/v1/engines/clinical_intelligence/summaries"
_OPAQUE_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_MAX_EVIDENCE_REFERENCES = 20


@dataclass(frozen=True)
class ClinicalReviewRequest:
	"""A bounded request to create a human-reviewable artifact, not a diagnosis."""

	review_question_ref: str
	evidence_refs: tuple[str, ...]

	def __post_init__(self) -> None:
		if not isinstance(self.review_question_ref, str) or not _OPAQUE_REFERENCE.fullmatch(
			self.review_question_ref
		):
			raise ValueError("review_question_ref must be an opaque reference")
		if (
			not isinstance(self.evidence_refs, tuple)
			or not self.evidence_refs
			or len(self.evidence_refs) > _MAX_EVIDENCE_REFERENCES
			or any(
				not isinstance(reference, str) or not _OPAQUE_REFERENCE.fullmatch(reference)
				for reference in self.evidence_refs
			)
			or len(set(self.evidence_refs)) != len(self.evidence_refs)
		):
			raise ValueError("evidence_refs must contain 1 to 20 unique opaque references")


@dataclass(frozen=True)
class ClinicalReviewArtifact:
	"""Provider receipt for a review artifact stored in its governed system."""

	review_ref: str
	evidence_refs: tuple[str, ...]

	def __post_init__(self) -> None:
		if not isinstance(self.review_ref, str) or not _OPAQUE_REFERENCE.fullmatch(self.review_ref):
			raise ValueError("review_ref must be an opaque reference")
		if (
			not isinstance(self.evidence_refs, tuple)
			or not self.evidence_refs
			or any(
				not isinstance(reference, str) or not _OPAQUE_REFERENCE.fullmatch(reference)
				for reference in self.evidence_refs
			)
		):
			raise ValueError("evidence_refs must contain opaque references")


class ClinicalReviewProvider(Protocol):
	def create_review(
		self, tenant_id: str, subject_ref: str, request: ClinicalReviewRequest,
	) -> ClinicalReviewArtifact: ...


class ClinicalEngine:
	"""Creates evidence-linked review artifacts only; never diagnoses or files records."""

	def __init__(
		self,
		provider: ClinicalReviewProvider | None,
		consent_verifier: EngineConsentVerifier | None,
	) -> None:
		self.provider = provider
		self.consent_verifier = consent_verifier

	def review(
		self, context: EngineRequestContext, request: ClinicalReviewRequest,
	) -> EngineResponse:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		if not isinstance(request, ClinicalReviewRequest):
			raise TypeError("request must be a ClinicalReviewRequest")
		if context.purpose != CLINICAL_REVIEW_PURPOSE:
			return self._withheld(context, "Clinical review requires its purpose-specific consent.")
		if context.subject_ref is None or context.consent_ref is None:
			return self._withheld(context, "Subject consent is required for clinical review.")
		if VERIFIED_CLINICAL_ROLE not in context.principal.roles:
			return self._withheld(context, "A verified clinical professional role is required.")
		if self.consent_verifier is None:
			return self._unavailable(context, "No trusted consent verifier is configured.")
		try:
			authorize_engine_context(context, CLINICAL_REVIEW_SCOPE, self.consent_verifier)
		except PermissionError:
			return self._withheld(context, "Clinical review authorization was not satisfied.")
		except ConsentVerificationUnavailable:
			return self._unavailable(context, "Clinical authorization could not be verified.")
		if self.provider is None:
			return self._unavailable(context, "No authorized clinical review provider is configured.")
		return self._create_review(context, request)

	def operations(self) -> tuple[EngineOperation, ...]:
		if self.consent_verifier is None:
			raise ValueError("Clinical operations require a consent verifier")

		def handle(
			context: EngineRequestContext, data: Mapping[str, Any],
		) -> EngineResponse:
			if VERIFIED_CLINICAL_ROLE not in context.principal.roles:
				raise PermissionError("A verified clinical professional role is required")
			request = _clinical_request(data)
			return self.review(context, request)

		return (EngineOperation(
			path=CLINICAL_OPERATION_PATH,
			engine_id=CLINICAL_ENGINE_ID,
			required_scope=CLINICAL_REVIEW_SCOPE,
			purpose=CLINICAL_REVIEW_PURPOSE,
			handler=handle,
			consent_verifier=self.consent_verifier,
			request_data_schema={
				"type": "object",
				"required": ["review_question_ref", "evidence_refs"],
				"properties": {
					"review_question_ref": {
						"type": "string",
						"pattern": "^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$",
					},
					"evidence_refs": {
						"type": "array",
						"minItems": 1,
						"maxItems": 20,
						"items": {
							"type": "string",
							"pattern": "^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$",
						},
					},
				},
				"additionalProperties": False,
			},
		),)

	def _create_review(
		self, context: EngineRequestContext, request: ClinicalReviewRequest,
	) -> EngineResponse:
		if self.provider is None or context.subject_ref is None:
			return self._unavailable(context, "No authorized clinical review provider is configured.")
		try:
			artifact = self.provider.create_review(context.tenant_id, context.subject_ref, request)
			if not isinstance(artifact, ClinicalReviewArtifact):
				raise TypeError("Provider returned an unsupported review artifact")
			if not set(artifact.evidence_refs).issubset(request.evidence_refs):
				raise ValueError("Provider referenced evidence outside the request")
		except (EngineUnavailableError, ConnectionError, OSError, TimeoutError, TypeError, ValueError):
			return self._unavailable(context, "Clinical review provider could not complete the request.")
		return EngineResponse(
			engine_id=CLINICAL_ENGINE_ID,
			request_id=context.request_id,
			status=EngineResponseStatus.COMPLETED,
			result={
				"review_artifact_ref": artifact.review_ref,
				"human_review_required": True,
				"automated_diagnosis": False,
				"automated_filing": False,
			},
			evidence_refs=artifact.evidence_refs,
			limitations=(
				"This service creates a review artifact; it does not diagnose or file records.",
				"Clinical decisions require review by an authorized professional.",
			),
		)

	@staticmethod
	def _withheld(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			CLINICAL_ENGINE_ID, context.request_id, EngineResponseStatus.WITHHELD, {},
			uncertainty=reason,
			limitations=("No clinical content is returned when authorization is not satisfied.",),
		)

	@staticmethod
	def _unavailable(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			CLINICAL_ENGINE_ID, context.request_id, EngineResponseStatus.UNAVAILABLE, {},
			uncertainty=reason,
			limitations=("No clinical content is returned when a trusted service is unavailable.",),
		)


def _clinical_request(data: Mapping[str, Any]) -> ClinicalReviewRequest:
	if not isinstance(data, Mapping):
		raise TypeError("data must be an object")
	if set(data) != {"review_question_ref", "evidence_refs"}:
		raise ValueError("Clinical review data must contain review_question_ref and evidence_refs")
	evidence_refs = data["evidence_refs"]
	if not isinstance(evidence_refs, list):
		raise TypeError("evidence_refs must be an array")
	return ClinicalReviewRequest(data["review_question_ref"], tuple(evidence_refs))
