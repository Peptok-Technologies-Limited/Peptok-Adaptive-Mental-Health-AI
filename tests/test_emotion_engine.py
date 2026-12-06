from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.emotion import (
	EMOTION_SCOPE,
	EmotionEngine,
	EmotionInference,
	EmotionInput,
	EmotionProviderResult,
)


def _context(
	scopes: frozenset[str] = frozenset({EMOTION_SCOPE}),
	*, with_consent: bool = True,
) -> EngineRequestContext:
	return EngineRequestContext(
		TenantPrincipal("tenant-1", "client-1", scopes),
		"request-2",
		"emotional_intelligence_interpretation",
		subject_ref="subject-1" if with_consent else None,
		consent_ref="consent-1" if with_consent else None,
	)


def _request() -> EmotionInput:
	return EmotionInput(
		"I feel sad and tired.",
		"message-1",
		user_reported=("sad",),
	)


class _Consent:
	def __init__(self, authorized=True):
		self.authorized = authorized
		self.calls = []

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls.append((tenant_id, subject_ref, consent_ref, purpose))
		return self.authorized


def test_emotion_requires_verified_subject_consent_before_provider_use():
	class Provider:
		called = False

		def interpret(self, request):
			self.called = True
			raise AssertionError("provider must not be called")

	provider = Provider()
	with pytest.raises(PermissionError, match="requires subject-level consent"):
		EmotionEngine(provider, _Consent()).interpret(
			_context(with_consent=False), _request(),
		)
	assert not provider.called

	with pytest.raises(PermissionError, match="purpose-specific consent"):
		EmotionEngine(provider, _Consent(False)).interpret(_context(), _request())
	assert not provider.called


def test_no_provider_returns_unavailable_for_text_interpretation():
	consent = _Consent()
	response = EmotionEngine(consent_verifier=consent).interpret(_context(), _request())

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}
	assert consent.calls == [(
		"tenant-1", "subject-1", "consent-1", "emotional_intelligence_interpretation",
	)]


def test_emotion_separates_reported_and_inferred_output_and_preserves_uncertainty():
	class Provider:
		def interpret(self, request):
			assert request == _request()
			return EmotionProviderResult(
				inferences=(EmotionInference(
					"sadness", ("message-1",),
					"moderate",
				),),
				uncertainty_level="moderate",
			)

	response = EmotionEngine(Provider(), _Consent()).interpret(_context(), _request())

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result["user_reported"] == [{
		"label": "sad",
		"source": "user_reported",
		"evidence_refs": ["message-1"],
	}]
	assert response.result["model_inferred"] == [{
		"label": "sadness",
		"source": "model_inferred",
		"evidence_refs": ["message-1"],
		"uncertainty": "The provider marked this interpretation as moderately uncertain.",
	}]
	assert response.uncertainty == "The provider marked this interpretation as moderately uncertain."
	assert any("sensitive-trait" in item for item in response.limitations)
	assert any("not a calibrated probability" in item for item in response.limitations)


def test_sensitive_trait_or_unknown_evidence_provider_output_is_unavailable():
	class Provider:
		def __init__(self, output):
			self.output = output

		def interpret(self, request):
			return self.output

	for provider_result in (
		{"inferences": []},
		EmotionProviderResult(
			inferences=(EmotionInference(
				"anger", ("other-message",), "high",
			),),
			uncertainty_level="high",
		),
	):
		response = EmotionEngine(Provider(provider_result), _Consent()).interpret(
			_context(), _request(),
		)
		assert response.status is EngineResponseStatus.UNAVAILABLE
		assert response.result == {}
		assert response.evidence_refs == ()


def test_provider_cannot_emit_sensitive_trait_labels():
	with pytest.raises(ValueError, match="allowed affect inference"):
		EmotionInference("depressed", ("message-1",), "moderate")
	with pytest.raises(ValueError, match="uncertainty_level"):
		EmotionProviderResult((), "diagnosis: depression")


def test_user_reported_emotion_labels_are_bounded_and_unique():
	with pytest.raises(ValueError, match="at most 20 labels"):
		EmotionInput("I feel okay.", "message-1", tuple(f"label-{i}" for i in range(21)))
	with pytest.raises(ValueError, match="must be unique"):
		EmotionInput("I feel okay.", "message-1", ("calm", "calm"))


def test_emotion_scope_is_required_before_provider_use():
	class Provider:
		called = False

		def interpret(self, request):
			self.called = True
			raise AssertionError("provider must not be called")

	provider = Provider()
	with pytest.raises(PermissionError, match="required scope"):
		EmotionEngine(provider, _Consent()).interpret(
			_context(frozenset()), _request(),
		)
	assert not provider.called


def test_emotion_operation_declares_authenticated_consent_scoped_route():
	consent = _Consent()
	operation, = EmotionEngine(consent_verifier=consent).operations()

	assert operation.path == "/v1/engines/emotional_intelligence/interpretations"
	assert operation.engine_id == "emotional_intelligence"
	assert operation.required_scope == EMOTION_SCOPE
	assert operation.purpose == "emotional_intelligence_interpretation"
	assert operation.subject_scoped is True
	assert operation.consent_verifier is consent
	validator = Draft202012Validator(operation.request_data_schema)
	assert not validator.is_valid({
		"text": "I feel okay.",
		"text_ref": "message-1",
		"user_reported": [f"label-{index}" for index in range(21)],
	})

	response = operation.handler(_context(), {
		"text": "I feel sad.",
		"text_ref": "message-1",
		"user_reported": ["sad"],
	})
	assert response.engine_id == operation.engine_id
	assert response.status is EngineResponseStatus.UNAVAILABLE
