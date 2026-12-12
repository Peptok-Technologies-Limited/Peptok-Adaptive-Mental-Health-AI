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

EMOTION_SCOPE = "emotion:interpret"
EMOTION_PURPOSE = "emotional_intelligence_interpretation"
EMOTION_ENGINE_ID = "emotional_intelligence"
EMOTION_PATH = "/v1/engines/emotional_intelligence/interpretations"
_REFERENCE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$")
_INFERABLE_AFFECTS = frozenset({
	"anger", "calm", "confusion", "disgust", "fear", "joy", "sadness",
	"surprise", "mixed", "unclear",
})
_MAX_USER_REPORTED_LABELS = 20
_MAX_USER_REPORTED_CONTEXT = 1000
_UNCERTAINTY_DESCRIPTIONS = {
	"not_estimated": "Uncertainty was not estimated by the configured provider.",
	"low": "The provider marked this interpretation as lower uncertainty; it is not clinical certainty.",
	"moderate": "The provider marked this interpretation as moderately uncertain.",
	"high": "The provider marked this interpretation as highly uncertain.",
}
_LIMITATIONS = (
	"Model-inferred affect is uncertain, is not a diagnosis, and is not a sensitive-trait assessment.",
	"Text alone may not represent the user's feelings or circumstances.",
	"Provider uncertainty is qualitative and is not a calibrated probability.",
)


def _text(value: object, name: str, *, maximum: int = 4000) -> str:
	if not isinstance(value, str) or not value.strip() or len(value) > maximum:
		raise ValueError(f"{name} must be non-empty text of at most {maximum} characters")
	return value.strip()


def _refs(values: object, name: str) -> tuple[str, ...]:
	if not isinstance(values, tuple) or not values or any(
		not isinstance(value, str) or not _REFERENCE.fullmatch(value) for value in values
	):
		raise ValueError(f"{name} must contain opaque evidence references")
	if len(values) != len(set(values)):
		raise ValueError(f"{name} must not contain duplicate evidence references")
	return values


@dataclass(frozen=True)
class EmotionInput:
	text: str
	text_ref: str
	user_reported: tuple[str, ...] = ()
	user_reported_context: str | None = None
	offer_follow_up: bool = False

	def __post_init__(self) -> None:
		_text(self.text, "text")
		_refs((self.text_ref,), "text_ref")
		if not isinstance(self.user_reported, tuple):
			raise TypeError("user_reported must be a tuple of user-reported labels")
		if len(self.user_reported) > _MAX_USER_REPORTED_LABELS:
			raise ValueError(
				f"user_reported must contain at most {_MAX_USER_REPORTED_LABELS} labels"
			)
		for label in self.user_reported:
			_text(label, "user-reported label", maximum=200)
		if len(set(self.user_reported)) != len(self.user_reported):
			raise ValueError("user_reported labels must be unique")
		if self.user_reported_context is not None:
			_text(
				self.user_reported_context,
				"user-reported context",
				maximum=_MAX_USER_REPORTED_CONTEXT,
			)
		if not isinstance(self.offer_follow_up, bool):
			raise TypeError("offer_follow_up must be a boolean")


@dataclass(frozen=True)
class EmotionInference:
	label: str
	evidence_refs: tuple[str, ...]
	uncertainty_level: str

	def __post_init__(self) -> None:
		if self.label not in _INFERABLE_AFFECTS:
			raise ValueError("label is not an allowed affect inference")
		_refs(self.evidence_refs, "evidence_refs")
		if self.uncertainty_level not in _UNCERTAINTY_DESCRIPTIONS:
			raise ValueError("uncertainty_level is not supported")


@dataclass(frozen=True)
class EmotionProviderResult:
	inferences: tuple[EmotionInference, ...]
	uncertainty_level: str

	def __post_init__(self) -> None:
		if not isinstance(self.inferences, tuple) or any(
			not isinstance(item, EmotionInference) for item in self.inferences
		):
			raise ValueError("inferences must be a tuple of EmotionInference values")
		if self.uncertainty_level not in _UNCERTAINTY_DESCRIPTIONS:
			raise ValueError("uncertainty_level is not supported")


class EmotionProvider(Protocol):
	"""Injected text-affect provider; sensitive-trait inference is not permitted."""

	def interpret(self, request: EmotionInput) -> EmotionProviderResult:
		...


class EmotionEngine:
	"""Consent-gated distinction between a user's report and uncertain text inference."""

	def __init__(
		self,
		provider: EmotionProvider | None = None,
		consent_verifier: EngineConsentVerifier | None = None,
	):
		self.provider = provider
		self.consent_verifier = consent_verifier

	def interpret(
		self, context: EngineRequestContext, request: EmotionInput,
	) -> EngineResponse:
		if not isinstance(context, EngineRequestContext):
			raise TypeError("context must be an EngineRequestContext")
		if context.subject_ref is None or context.consent_ref is None:
			raise PermissionError("Emotion interpretation requires subject-level consent")
		if context.purpose != EMOTION_PURPOSE:
			raise PermissionError("Emotion interpretation requires purpose-specific consent")
		authorize_engine_context(context, EMOTION_SCOPE, self.consent_verifier)
		if not isinstance(request, EmotionInput):
			raise TypeError("request must be an EmotionInput")
		if self.provider is None:
			return self._unavailable(context, "No emotion interpretation provider is configured.")

		try:
			contextual_interpret = getattr(self.provider, "interpret_with_context", None)
			result = (
				contextual_interpret(context, request)
				if callable(contextual_interpret)
				else self.provider.interpret(request)
			)
			if not isinstance(result, EmotionProviderResult):
				return self._unavailable(context, "The emotion provider returned an invalid result.")
			if any(
				reference != request.text_ref
				for inference in result.inferences
				for reference in inference.evidence_refs
			):
				return self._unavailable(context, "The emotion provider returned an unknown evidence reference.")
		except EngineUnavailableError:
			return self._unavailable(context, "The emotion provider is unavailable.")
		except (ConnectionError, OSError, TimeoutError, TypeError, ValueError):
			return self._unavailable(context, "The emotion provider could not complete the request.")

		user_reported = [
			{
				"label": label,
				"source": "user_reported",
				"evidence_refs": [request.text_ref],
			}
			for label in request.user_reported
		]
		model_inferred = [
			{
				"label": inference.label,
				"source": "model_inferred",
				"evidence_refs": list(inference.evidence_refs),
				"uncertainty": _UNCERTAINTY_DESCRIPTIONS[inference.uncertainty_level],
			}
			for inference in result.inferences
		]
		user_reported_context = None
		follow_up_prompts: list[str] = []
		if request.user_reported_context is not None:
			user_reported_context = {
				"text": request.user_reported_context,
				"source": "user_reported",
				"evidence_refs": [request.text_ref],
			}
			if request.offer_follow_up:
				follow_up_prompts = [
					"What feels most pressing to you right now?",
				]
		status = (
			EngineResponseStatus.COMPLETED
			if model_inferred
			else EngineResponseStatus.INSUFFICIENT_EVIDENCE
		)
		evidence_refs = tuple(dict.fromkeys(
			([request.text_ref] if user_reported or user_reported_context is not None else [])
			+ [
				reference
				for inference in result.inferences
				for reference in inference.evidence_refs
			]
		))
		response_result: dict[str, Any] = {
			"user_reported": user_reported,
			"model_inferred": model_inferred,
		}
		if user_reported_context is not None:
			reported_text = request.user_reported_context.rstrip()
			reflection_ending = (
				"" if reported_text.endswith((".", "!", "?", "…")) else "."
			)
			response_result.update({
				"user_reported_context": user_reported_context,
				"reflection": {
					"text": (
						f"You shared: “{reported_text}”{reflection_ending} "
						"I may not have the full picture; please correct me if I misunderstood."
					),
					"source": "user_reported",
					"uncertainty": (
						"This reflects only what you chose to share; it is not an assessment."
					),
				},
				"follow_up_prompts": follow_up_prompts,
			})
		return EngineResponse(
			EMOTION_ENGINE_ID,
			context.request_id,
			status,
			response_result,
			evidence_refs=evidence_refs,
			uncertainty=_UNCERTAINTY_DESCRIPTIONS[result.uncertainty_level],
			limitations=_LIMITATIONS,
		)

	@staticmethod
	def _unavailable(context: EngineRequestContext, reason: str) -> EngineResponse:
		return EngineResponse(
			EMOTION_ENGINE_ID,
			context.request_id,
			EngineResponseStatus.UNAVAILABLE,
			{},
			uncertainty=reason,
			limitations=_LIMITATIONS,
		)

	def operations(self) -> tuple[EngineOperation, ...]:
		if self.consent_verifier is None:
			raise RuntimeError("A consent verifier is required to expose emotion routes")
		return (EngineOperation(
			path=EMOTION_PATH,
			engine_id=EMOTION_ENGINE_ID,
			required_scope=EMOTION_SCOPE,
			purpose=EMOTION_PURPOSE,
			handler=self._handle,
			subject_scoped=True,
			consent_verifier=self.consent_verifier,
			request_data_schema={
				"type": "object",
				"required": ["text", "text_ref"],
				"properties": {
					"text": {"type": "string", "minLength": 1, "maxLength": 4000},
					"user_reported_context": {
						"type": "string",
						"minLength": 1,
						"maxLength": _MAX_USER_REPORTED_CONTEXT,
					},
					"offer_follow_up": {"type": "boolean"},
					"text_ref": {
						"type": "string",
						"pattern": "^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$",
					},
					"user_reported": {
						"type": "array",
						"maxItems": _MAX_USER_REPORTED_LABELS,
						"uniqueItems": True,
						"items": {"type": "string", "minLength": 1, "maxLength": 200},
					},
				},
				"additionalProperties": False,
			},
		),)

	def _handle(
		self, context: EngineRequestContext, data: Mapping[str, Any],
	) -> EngineResponse:
		if not isinstance(data, Mapping) or set(data).difference({
			"text", "text_ref", "user_reported", "user_reported_context", "offer_follow_up",
		}):
			raise ValueError("Emotion data contains unsupported fields")
		user_reported = data.get("user_reported", [])
		if not isinstance(user_reported, list):
			raise TypeError("user_reported must be an array")
		return self.interpret(
			context,
			EmotionInput(
				text=data.get("text"),
				text_ref=data.get("text_ref"),
				user_reported=tuple(user_reported),
				user_reported_context=data.get("user_reported_context"),
				offer_follow_up=data.get("offer_follow_up", False),
			),
		)
