from __future__ import annotations

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.emotion import (
	EMOTION_SCOPE,
	EmotionEngine,
	EmotionInput,
	EmotionProviderResult,
)


def _context(*, with_consent: bool = True) -> EngineRequestContext:
	return EngineRequestContext(
		TenantPrincipal("tenant-1", "client-1", frozenset({EMOTION_SCOPE})),
		"request-context",
		"emotional_intelligence_interpretation",
		subject_ref="subject-1" if with_consent else None,
		consent_ref="consent-1" if with_consent else None,
	)


def _request(*, offer_follow_up: bool = True) -> EmotionInput:
	return EmotionInput(
		text="Work has felt like too much lately.",
		text_ref="message-context",
		user_reported_context="I feel overwhelmed by work lately.",
		offer_follow_up=offer_follow_up,
	)


class _Consent:
	def __init__(self, authorized: bool = True):
		self.authorized = authorized
		self.calls = 0

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls += 1
		return self.authorized


def test_context_reflection_requires_consent_before_provider_use():
	class Provider:
		called = False

		def interpret(self, request):
			self.called = True
			raise AssertionError("provider must not be called without consent")

	provider = Provider()
	with pytest.raises(PermissionError, match="subject-level consent"):
		EmotionEngine(provider, _Consent()).interpret(
			_context(with_consent=False), _request(),
		)
	assert not provider.called

	consent = _Consent(authorized=False)
	with pytest.raises(PermissionError, match="purpose-specific consent"):
		EmotionEngine(provider, consent).interpret(_context(), _request())
	assert consent.calls == 1
	assert not provider.called


def test_provider_failure_withholds_context_reflection_and_reports_unavailable():
	class Provider:
		def interpret(self, request):
			raise ConnectionError("provider offline")

	response = EmotionEngine(Provider(), _Consent()).interpret(
		_context(), _request(),
	)

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}
	assert response.evidence_refs == ()


def test_overwhelmed_context_is_reflected_as_user_report_with_optional_prompt():
	class Provider:
		def interpret(self, request):
			assert request.user_reported_context == "I feel overwhelmed by work lately."
			return EmotionProviderResult((), "high")

	engine = EmotionEngine(Provider(), _Consent())
	operation, = engine.operations()
	response = operation.handler(_context(), {
		"text": "Work has felt like too much lately.",
		"text_ref": "message-context",
		"user_reported_context": "I feel overwhelmed by work lately.",
		"offer_follow_up": True,
	})

	assert response.status is EngineResponseStatus.INSUFFICIENT_EVIDENCE
	assert response.result["user_reported_context"] == {
		"text": "I feel overwhelmed by work lately.",
		"source": "user_reported",
		"evidence_refs": ["message-context"],
	}
	assert response.result["model_inferred"] == []
	assert response.result["reflection"] == {
		"text": (
			"You shared: “I feel overwhelmed by work lately.” "
			"I may not have the full picture; please correct me if I misunderstood."
		),
		"source": "user_reported",
		"uncertainty": (
			"This reflects only what you chose to share; it is not an assessment."
		),
	}
	assert response.result["follow_up_prompts"] == [
		"What feels most pressing to you right now?",
	]
	assert response.evidence_refs == ("message-context",)

	class PromptOptOutProvider:
		def interpret(self, request):
			return EmotionProviderResult((), "high")

	opted_out = EmotionEngine(PromptOptOutProvider(), _Consent()).interpret(
		_context(), _request(offer_follow_up=False),
	)
	assert opted_out.result["follow_up_prompts"] == []


def test_user_reported_context_is_bounded_and_follow_up_flag_is_boolean():
	with pytest.raises(ValueError, match="at most 1000 characters"):
		EmotionInput("Context", "message-context", user_reported_context="x" * 1001)
	with pytest.raises(TypeError, match="must be a boolean"):
		EmotionInput("Context", "message-context", offer_follow_up="yes")
