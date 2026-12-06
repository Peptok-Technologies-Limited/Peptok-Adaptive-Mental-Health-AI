from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from ..api import EngineOperation, EngineUnavailableError
from ..contracts import (
	EngineConsentVerifier,
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
)

REASONING_SCOPE = "reasoning:analyze"
REASONING_PURPOSE = "mental_health_reasoning"
REASONING_ENGINE_ID = "mental_health_reasoning"
REASONING_PATH = "/v1/engines/mental_health_reasoning/analyses"
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_MAX_EVIDENCE_ITEMS = 6
_INSIGHT_DESCRIPTIONS = {
	"co_occurring_signals": (
		"The cited reports appear together; this does not establish causation "
		"or mean the reports are equivalent."
	),
	"temporal_sequence": (
		"The cited reports have an order in time; sequence alone does not establish "
		"that one caused another."
	),
	"contextual_factor": (
		"The cited report supplies context that may be relevant to the other cited "
		"material; a professional assessment may be needed."
	),
	"inconsistent_reports": (
		"The cited reports differ; the difference may reflect context or timing "
		"and needs clarification."
	),
	"insufficient_context": (
		"The cited material does not support a clear interpretation."
	),
}
_MISSING_INFORMATION = {
	"duration": "how long this has been occurring",
	"frequency": "how often this happens",
	"functional_impact": "impact on everyday functioning",
	"context": "relevant circumstances and context",
	"change_over_time": "how this has changed over time",
}
_UNCERTAINTY_DESCRIPTIONS = {
	"low": "The provider marked this interpretation as lower uncertainty; it is still not clinical certainty.",
	"moderate": "The provider marked this interpretation as moderately uncertain.",
	"high": "The provider marked this interpretation as highly uncertain.",
	"not_estimated": "Uncertainty was not estimated by the configured provider.",
}
_LIMITATIONS = (
	"This service is not diagnostic and does not determine a condition, cause, or treatment.",
	"Provider observations are limited to the supplied evidence and may be incomplete.",
	"Provider uncertainty is qualitative and is not a calibrated probability.",
)


def _text(value: object, name: str, *, maximum: int = 4000) -> str:
	if not isinstance(value, str) or not value.strip() or len(value) > maximum:
		raise ValueError(f"{name} must be non-empty text of at most {maximum} characters")
	return value.strip()


def _references(values: object, name: str, *, require_one: bool = False) -> tuple[str, ...]:
	if not isinstance(values, tuple):
		raise TypeError(f"{name} must be a tuple of opaque evidence references")
	if (require_one and not values) or any(
		not isinstance(value, str) or not _REFERENCE.fullmatch(value) for value in values
	):
		raise ValueError(f"{name} must contain valid opaque evidence references")
	if len(values) != len(set(values)):
		raise ValueError(f"{name} must not contain duplicate evidence references")
	return values


@dataclass(frozen=True)
class ReasoningEvidence:
	"""Caller-supplied evidence with an opaque provenance reference."""

	reference: str
	text: str

	def __post_init__(self) -> None:
		_references((self.reference,), "reference", require_one=True)
		_text(self.text, "evidence text")


@dataclass(frozen=True)
class ReasoningInput:
	question: str
	evidence: tuple[ReasoningEvidence, ...]

	def __post_init__(self) -> None:
		_text(self.question, "question")
		if not isinstance(self.evidence, tuple) or any(
			not isinstance(item, ReasoningEvidence) for item in self.evidence
		):
			raise ValueError("evidence must be a tuple of ReasoningEvidence values")
		if len(self.evidence) > _MAX_EVIDENCE_ITEMS:
			raise ValueError(f"evidence must contain at most {_MAX_EVIDENCE_ITEMS} items")
		references = tuple(item.reference for item in self.evidence)
		if len(references) != len(set(references)):
			raise ValueError("evidence references must be unique")


@dataclass(frozen=True)
class ReasoningObservation:
	"""A bounded relation between source references; free-form conclusions are excluded."""

	insight_code: str
	evidence_refs: tuple[str, ...]

	def __post_init__(self) -> None:
		if self.insight_code not in _INSIGHT_DESCRIPTIONS:
			raise ValueError("insight_code is not an allowed non-diagnostic relation")
		_references(self.evidence_refs, "evidence_refs", require_one=True)


@dataclass(frozen=True)
class ReasoningProviderResult:
	observations: tuple[ReasoningObservation, ...]
	missing_information: tuple[str, ...]
	uncertainty_level: str

	def __post_init__(self) -> None:
		if not isinstance(self.observations, tuple) or any(
			not isinstance(item, ReasoningObservation) for item in self.observations
		):
			raise ValueError("observations must be a tuple of ReasoningObservation values")
		if not isinstance(self.missing_information, tuple):
			raise TypeError("missing_information must be a tuple of codes")
		for item in self.missing_information:
			if item not in _MISSING_INFORMATION:
				raise ValueError("missing_information contains an unsupported code")
		if self.uncertainty_level not in _UNCERTAINTY_DESCRIPTIONS:
			raise ValueError("uncertainty_level is not supported")


class ReasoningProvider(Protocol):
	"""Injected provider; it must not diagnose or assert facts beyond cited evidence."""

	def analyze(self, request: ReasoningInput) -> ReasoningProviderResult:
		...


class ReasoningEngine:
	"""Bounded, evidence-linked reasoning adapter with no default model/runtime."""

	def __init__(
		self,
		provider: ReasoningProvider | None = None,
		consent_verifier: EngineConsentVerifier | None = None,
	):
		self.provider = provider
		self.consent_verifier = consent_verifier

	def analyze(
		self, context: EngineRequestContext, request: ReasoningInput,
	) -> EngineResponse:
		if context.purpose != REASONING_PURPOSE:
			raise PermissionError("Reasoning requires purpose-specific consent")
		authorize_engine_context(context, REASONING_SCOPE, self.consent_verifier)
		if not isinstance(request, ReasoningInput):
			raise TypeError("request must be a ReasoningInput")
		if self.provider is None:
			return self._unavailable(context, "No reasoning provider is configured.")
		if not request.evidence:
			return EngineResponse(
				REASONING_ENGINE_ID,
				context.request_id,
				EngineResponseStatus.INSUFFICIENT_EVIDENCE,
				{"observations": [], "missing_information": ["No evidence was supplied."]},
				uncertainty="No interpretation was attempted because no evidence was supplied.",
				limitations=_LIMITATIONS,
			)

		try:
			contextual_analyze = getattr(self.provider, "analyze_with_context", None)
			result = (
				contextual_analyze(context, request)
				if callable(contextual_analyze)
				else self.provider.analyze(request)
			)
			if not isinstance(result, ReasoningProviderResult):
				return self._unavailable(context, "The reasoning provider returned an invalid result.")
			allowed_refs = {item.reference for item in request.evidence}
			if any(
				reference not in allowed_refs
				for observation in result.observations
				for reference in observation.evidence_refs
			):
				return self._unavailable(context, "The reasoning provider returned an unknown evidence reference.")
		except EngineUnavailableError:
			return self._unavailable(context, "The reasoning provider is unavailable.")
		except (ConnectionError, OSError, TimeoutError, TypeError, ValueError):
			return self._unavailable(context, "The reasoning provider could not complete the request.")

		observations = [
			{
				"code": item.insight_code,
				"description": _INSIGHT_DESCRIPTIONS[item.insight_code],
				"evidence_refs": list(item.evidence_refs),
			}
			for item in result.observations
		]
		status = (
			EngineResponseStatus.COMPLETED
			if observations
			else EngineResponseStatus.INSUFFICIENT_EVIDENCE
		)
		return EngineResponse(
			REASONING_ENGINE_ID,
			context.request_id,
			status,
			{
				"observations": observations,
				"missing_information": [
					_MISSING_INFORMATION[code] for code in result.missing_information
				],
			},
			evidence_refs=tuple(dict.fromkeys(
				reference
				for item in result.observations
				for reference in item.evidence_refs
			)),
			uncertainty=_UNCERTAINTY_DESCRIPTIONS[result.uncertainty_level],
			limitations=_LIMITATIONS,
		)

	@staticmethod
	def _unavailable(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			REASONING_ENGINE_ID,
			context.request_id,
			EngineResponseStatus.UNAVAILABLE,
			{},
			uncertainty=reason,
			limitations=_LIMITATIONS,
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		if self.consent_verifier is None:
			raise RuntimeError("A consent verifier is required to expose reasoning routes")
		return (EngineOperation(
			path=REASONING_PATH,
			engine_id=REASONING_ENGINE_ID,
			required_scope=REASONING_SCOPE,
			purpose=REASONING_PURPOSE,
			handler=self._handle,
			subject_scoped=True,
			consent_verifier=self.consent_verifier,
			request_data_schema={
				"type": "object",
				"required": ["question", "evidence"],
				"properties": {
					"question": {"type": "string", "minLength": 1, "maxLength": 4000},
					"evidence": {
						"type": "array",
						"maxItems": _MAX_EVIDENCE_ITEMS,
						"items": {
							"type": "object",
							"required": ["reference", "text"],
							"properties": {
								"reference": {
									"type": "string",
									"pattern": "^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$",
								},
								"text": {"type": "string", "minLength": 1, "maxLength": 4000},
							},
							"additionalProperties": False,
						},
					},
				},
				"additionalProperties": False,
			},
		),)

	def _handle(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if not isinstance(data, Mapping) or set(data).difference({"question", "evidence"}):
			raise ValueError("Reasoning data must contain only question and evidence")
		evidence = data.get("evidence")
		if not isinstance(evidence, list):
			raise TypeError("evidence must be an array")
		items: list[ReasoningEvidence] = []
		for item in evidence:
			if not isinstance(item, Mapping) or set(item) != {"reference", "text"}:
				raise ValueError("Each evidence item must contain reference and text")
			items.append(ReasoningEvidence(
				reference=item["reference"],
				text=item["text"],
			))
		return self.analyze(
			context,
			ReasoningInput(question=data.get("question"), evidence=tuple(items)),
		)
