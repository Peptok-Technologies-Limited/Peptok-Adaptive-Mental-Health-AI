from __future__ import annotations

import pytest
from jsonschema import Draft202012Validator

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence.contracts import EngineRequestContext, EngineResponseStatus
from pamha_core.intelligence.engines.reasoning import (
	REASONING_SCOPE,
	ReasoningEngine,
	ReasoningEvidence,
	ReasoningInput,
	ReasoningObservation,
	ReasoningProviderResult,
)


def _context(scopes: frozenset[str] = frozenset({REASONING_SCOPE})) -> EngineRequestContext:
	return EngineRequestContext(
		TenantPrincipal("tenant-1", "client-1", scopes),
		"request-1",
		"mental_health_reasoning",
		subject_ref="subject-1",
		consent_ref="consent-1",
	)


def _request() -> ReasoningInput:
	return ReasoningInput(
		question="What patterns are present?",
		evidence=(ReasoningEvidence("note-1", "I have slept poorly this week."),),
	)


class _Consent:
	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		return True


def test_missing_provider_is_unavailable_without_result_data():
	response = ReasoningEngine(consent_verifier=_Consent()).analyze(_context(), _request())

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}
	assert any("not diagnostic" in item for item in response.limitations)


def test_reasoning_preserves_uncertainty_missing_information_and_cited_evidence():
	class Provider:
		def analyze(self, request):
			assert request == _request()
			return ReasoningProviderResult(
				observations=(ReasoningObservation(
					"co_occurring_signals", ("note-1",),
				),),
				missing_information=("duration",),
				uncertainty_level="moderate",
			)

	response = ReasoningEngine(Provider(), _Consent()).analyze(_context(), _request())

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.evidence_refs == ("note-1",)
	assert "moderately uncertain" in response.uncertainty
	assert response.result["missing_information"] == [
		"how long this has been occurring",
	]
	assert response.result["observations"][0]["code"] == "co_occurring_signals"
	assert "does not establish causation" in response.result["observations"][0]["description"]
	assert any("not diagnostic" in item for item in response.limitations)
	assert any("not a calibrated probability" in item for item in response.limitations)


@pytest.mark.parametrize(
	"provider_result",
	[
		{"observations": []},
		ReasoningProviderResult(
			observations=(ReasoningObservation("co_occurring_signals", ("unknown-1",)),),
			missing_information=(),
			uncertainty_level="moderate",
		),
	],
)
def test_invalid_provider_shape_or_unknown_evidence_reference_is_unavailable(provider_result):
	class Provider:
		def analyze(self, request):
			return provider_result

	response = ReasoningEngine(Provider(), _Consent()).analyze(_context(), _request())

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}
	assert response.evidence_refs == ()


def test_reasoning_authorization_is_required_before_provider_use():
	class Provider:
		called = False

		def analyze(self, request):
			self.called = True
			raise AssertionError("provider must not be called")

	provider = Provider()
	with pytest.raises(PermissionError, match="required scope"):
		ReasoningEngine(provider, _Consent()).analyze(_context(frozenset()), _request())
	assert not provider.called


def test_empty_evidence_is_reported_as_insufficient_without_provider_inference():
	class Provider:
		called = False

		def analyze(self, request):
			self.called = True
			raise AssertionError("provider must not be called without evidence")

	provider = Provider()
	request = ReasoningInput(question="What is happening?", evidence=())
	response = ReasoningEngine(provider, _Consent()).analyze(_context(), request)

	assert response.status is EngineResponseStatus.INSUFFICIENT_EVIDENCE
	assert response.result["observations"] == []
	assert not provider.called


def test_reasoning_input_bounds_evidence_count():
	evidence = tuple(
		ReasoningEvidence(f"note-{index}", "A short observation.")
		for index in range(7)
	)
	with pytest.raises(ValueError, match="at most 6 items"):
		ReasoningInput("What patterns are present?", evidence)


def test_reasoning_operation_declares_authenticated_consent_scoped_route():
	consent = _Consent()
	operation, = ReasoningEngine(consent_verifier=consent).operations()

	assert operation.path == "/v1/engines/mental_health_reasoning/analyses"
	assert operation.engine_id == "mental_health_reasoning"
	assert operation.required_scope == REASONING_SCOPE
	assert operation.purpose == "mental_health_reasoning"
	assert operation.subject_scoped is True
	assert operation.consent_verifier is consent
	validator = Draft202012Validator(operation.request_data_schema)
	assert not validator.is_valid({
		"question": "What patterns are present?",
		"evidence": [
			{"reference": f"note-{index}", "text": "Short note"}
			for index in range(7)
		],
	})

	response = operation.handler(_context(), {
		"question": "What patterns are present?",
		"evidence": [{"reference": "note-1", "text": "I slept poorly this week."}],
	})
	assert response.engine_id == operation.engine_id
	assert response.status is EngineResponseStatus.UNAVAILABLE
