from __future__ import annotations

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence import (
	EngineRequestContext,
	EngineResponse,
	EngineResponseStatus,
	authorize_engine_context,
	serialize_engine_response,
)


def _principal(scopes=frozenset({"reasoning:analyze"})):
	return TenantPrincipal("tenant-contract", "client-1", scopes)


def test_engine_context_derives_tenant_and_checks_scope_and_purpose_consent():
	context = EngineRequestContext(
		_principal(), "req-1", "wellbeing_reasoning",
		subject_ref="subject-1", consent_ref="consent-1",
	)

	class ConsentVerifier:
		def __init__(self, authorized):
			self.authorized = authorized
			self.call = None

		def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
			self.call = (tenant_id, subject_ref, consent_ref, purpose)
			return self.authorized

	verifier = ConsentVerifier(True)
	authorize_engine_context(context, "reasoning:analyze", verifier)
	assert context.tenant_id == "tenant-contract"
	assert verifier.call == (
		"tenant-contract", "subject-1", "consent-1", "wellbeing_reasoning",
	)

	with pytest.raises(PermissionError, match="required scope"):
		authorize_engine_context(context, "clinical:write", verifier)
	with pytest.raises(PermissionError, match="purpose-specific consent"):
		authorize_engine_context(context, "reasoning:analyze", ConsentVerifier(False))
	with pytest.raises(RuntimeError, match="consent verifier"):
		authorize_engine_context(context, "reasoning:analyze")
	with pytest.raises(RuntimeError, match="could not be verified"):
		authorize_engine_context(
			context, "reasoning:analyze",
			type("UnavailableConsent", (), {
				"is_authorized": staticmethod(
					lambda *_args: (_ for _ in ()).throw(ConnectionError())
				),
			})(),
		)
	with pytest.raises(RuntimeError, match="invalid authorization"):
		authorize_engine_context(
			context, "reasoning:analyze",
			type("InvalidConsent", (), {
				"is_authorized": staticmethod(lambda *_args: "yes"),
			})(),
		)


def test_engine_context_rejects_untrusted_or_incomplete_context_values():
	with pytest.raises(TypeError, match="TenantPrincipal"):
		EngineRequestContext("tenant-string", "req-1", "wellbeing_reasoning")
	with pytest.raises(ValueError, match="supplied together"):
		EngineRequestContext(
			_principal(), "req-1", "wellbeing_reasoning", subject_ref="subject-1",
		)
	with pytest.raises(ValueError, match="contract version"):
		EngineRequestContext(_principal(), "req-1", "wellbeing_reasoning", contract_version="v2")


def test_engine_response_has_common_versioned_evidence_and_uncertainty_envelope():
	response = EngineResponse(
		"mental_health_reasoning",
		"req-1",
		EngineResponseStatus.INSUFFICIENT_EVIDENCE,
		{"observations": ["limited_context"]},
		evidence_refs=("knowledge-item:version-2",),
		uncertainty="Additional user-provided context is needed.",
		limitations=("This is educational, not diagnostic.",),
	)

	assert serialize_engine_response(response) == {
		"contract_version": "v1",
		"engine_id": "mental_health_reasoning",
		"request_id": "req-1",
		"status": "insufficient_evidence",
		"result": {"observations": ["limited_context"]},
		"evidence_refs": ["knowledge-item:version-2"],
		"uncertainty": "Additional user-provided context is needed.",
		"limitations": ["This is educational, not diagnostic."],
	}

	with pytest.raises(ValueError, match="finite JSON"):
		EngineResponse(
			"mental_health_reasoning", "req-1", EngineResponseStatus.COMPLETED,
			{"confidence": float("nan")},
		)
	with pytest.raises(ValueError, match="must not expose"):
		EngineResponse(
			"risk_intelligence", "req-1", EngineResponseStatus.WITHHELD,
			{"decision": "restricted"},
		)
