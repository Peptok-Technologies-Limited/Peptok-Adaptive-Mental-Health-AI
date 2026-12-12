from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.intelligence import (
	EngineRequestContext,
	EngineResponseStatus,
)
from pamha_core.intelligence.engines.risk import (
	RISK_PURPOSE,
	RISK_REQUIRED_SCOPE,
	RISK_ROUTE,
	RiskIntelligenceEngine,
)
from pamha_core.recommendations.intelligence.contracts import (
	SafetyAction,
)
from pamha_core.safety import PAMHASafetyProvider, SafetyAssessment

TENANT = "tenant:risk"
SUBJECT = "subject:risk"


def _principal(scopes=frozenset({RISK_REQUIRED_SCOPE})) -> TenantPrincipal:
	return TenantPrincipal(TENANT, "client:risk", scopes)


def _context(
	*,
	purpose=RISK_PURPOSE,
	scopes=frozenset({RISK_REQUIRED_SCOPE}),
	tenant=TENANT,
	subject=SUBJECT,
):
	return EngineRequestContext(
		TenantPrincipal(tenant, "client:risk", scopes),
		"risk-request-1",
		purpose,
		subject_ref=subject,
		consent_ref="consent:risk",
	)


class ConsentVerifier:
	def __init__(self, authorized=True):
		self.authorized = authorized
		self.calls = []

	def is_authorized(self, tenant_id, subject_ref, consent_ref, purpose):
		self.calls.append((tenant_id, subject_ref, consent_ref, purpose))
		return self.authorized


class AssessmentStore:
	def __init__(self, assessment=None):
		self.assessment = assessment
		self.calls = []

	def current_for(self, tenant_id, subject_ref):
		self.calls.append((tenant_id, subject_ref))
		return self.assessment


def _assessment(*, action=SafetyAction.ALLOW, tenant_id=TENANT, subject_ref=SUBJECT,
			   checked_at=None, expires_at=None, allowed_pillars=None):
	now = datetime.now(timezone.utc)
	return SafetyAssessment(
		tenant_id=tenant_id,
		subject_ref=subject_ref,
		decision_ref="external:risk-decision",
		policy_version="external-risk-policy-v1",
		action=action,
		checked_at=checked_at or now,
		expires_at=expires_at or now + timedelta(minutes=2),
		allowed_pillars=(
			allowed_pillars if allowed_pillars is not None
			else ("REC-002",) if action == SafetyAction.RESTRICT else ()
		),
	)


def test_requires_risk_scope_and_purpose_specific_consent():
	store = AssessmentStore(_assessment())
	engine = RiskIntelligenceEngine(PAMHASafetyProvider(store))
	verifier = ConsentVerifier(True)

	with pytest.raises(PermissionError, match="required scope"):
		engine.evaluate(
			_context(scopes=frozenset({"recommendations:intelligence:generate"})),
			verifier,
		)
	with pytest.raises(PermissionError, match="Risk intelligence"):
		engine.evaluate(_context(purpose="generic_wellbeing"), verifier)
	with pytest.raises(PermissionError, match="purpose-specific consent"):
		engine.evaluate(_context(), ConsentVerifier(False))

	assert verifier.calls == []


def test_missing_provider_is_explicitly_unavailable():
	response = RiskIntelligenceEngine().evaluate(_context(), ConsentVerifier(True))

	assert response.status == EngineResponseStatus.UNAVAILABLE
	assert response.result == {}
	assert response.evidence_refs == ()
	assert "No external risk assessor" in response.uncertainty


def test_local_crisis_detection_escalates_without_external_assessor():
	class Router:
		def __init__(self):
			self.calls = []

		def route(self, principal, subject_ref, *, request_id, decision_ref):
			self.calls.append((principal, subject_ref, request_id, decision_ref))
			return "host-handoff:crisis-1"

	router = Router()
	engine = RiskIntelligenceEngine(escalation_router=router)

	response = engine.evaluate(
		_context(),
		ConsentVerifier(True),
		crisis_text="I am going to hurt myself tonight",
	)

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result["action"] == "escalate"
	assert response.result["handoff_status"] == "routed"
	assert router.calls
	assert router.calls[0][1] == SUBJECT
	assert router.calls[0][3].startswith("pamha-crisis:")


@pytest.mark.parametrize("assessment_kind", ["missing", "stale", "wrong-tenant", "wrong-subject", "invalid"])
def test_missing_stale_or_invalid_assessment_is_withheld(assessment_kind):
	now = datetime.now(timezone.utc)
	assessment = {
		"missing": None,
		"stale": _assessment(checked_at=now - timedelta(minutes=6),
							 expires_at=now + timedelta(minutes=1)),
		"wrong-tenant": _assessment(tenant_id="tenant:other"),
		"wrong-subject": _assessment(subject_ref="subject:other"),
		"invalid": {"action": "allow"},
	}[assessment_kind]

	store = AssessmentStore(assessment)
	response = RiskIntelligenceEngine(PAMHASafetyProvider(store)).evaluate(
		_context(), ConsentVerifier(True),
	)

	assert response.status == EngineResponseStatus.WITHHELD
	assert response.result == {}
	assert response.evidence_refs == ()


def test_current_assessment_exposes_only_action_and_decision_ref():
	store = AssessmentStore(_assessment(action=SafetyAction.RESTRICT))
	response = RiskIntelligenceEngine(PAMHASafetyProvider(store)).evaluate(
		_context(), ConsentVerifier(True),
	)

	assert response.status == EngineResponseStatus.COMPLETED
	assert response.result == {
		"action": "restrict",
		"decision_ref": "external:risk-decision",
	}
	assert set(response.result) == {"action", "decision_ref"}
	assert store.calls == [(TENANT, SUBJECT)]


def test_escalation_is_not_reported_as_routed_without_host_router():
	engine = RiskIntelligenceEngine(
		PAMHASafetyProvider(AssessmentStore(_assessment(action=SafetyAction.ESCALATE))),
	)

	response = engine.evaluate(_context(), ConsentVerifier(True))

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}
	assert "routing is unavailable" in response.uncertainty


def test_escalation_routes_only_opaque_decision_and_subject_references():
	class Router:
		def __init__(self):
			self.calls = []

		def route(self, principal, subject_ref, *, request_id, decision_ref):
			self.calls.append((principal, subject_ref, request_id, decision_ref))
			return "host-handoff:opaque-1"

	router = Router()
	engine = RiskIntelligenceEngine(
		PAMHASafetyProvider(AssessmentStore(_assessment(action=SafetyAction.ESCALATE))),
		escalation_router=router,
	)

	response = engine.evaluate(_context(), ConsentVerifier(True))

	assert response.status is EngineResponseStatus.COMPLETED
	assert response.result == {
		"action": "escalate",
		"handoff_ref": "host-handoff:opaque-1",
		"handoff_status": "routed",
	}
	assert router.calls == [
		(_context().principal, SUBJECT, "risk-request-1", "external:risk-decision"),
	]
	assert any("does not confirm human acknowledgement" in item for item in response.limitations)


@pytest.mark.parametrize("router_result", ["invalid receipt", None])
def test_invalid_or_failed_escalation_router_fails_closed(router_result):
	class Router:
		def route(self, principal, subject_ref, *, request_id, decision_ref):
			if router_result is None:
				raise OSError("handoff unavailable")
			return router_result

	engine = RiskIntelligenceEngine(
		PAMHASafetyProvider(AssessmentStore(_assessment(action=SafetyAction.ESCALATE))),
		escalation_router=Router(),
	)

	response = engine.evaluate(_context(), ConsentVerifier(True))

	assert response.status is EngineResponseStatus.UNAVAILABLE
	assert response.result == {}


def test_assessor_exception_is_explicitly_unavailable():
	class FailingProvider:
		def evaluate(self, principal, subject_ref, facts):
			raise OSError("assessor unavailable")

	response = RiskIntelligenceEngine(FailingProvider()).evaluate(
		_context(), ConsentVerifier(True),
	)

	assert response.status == EngineResponseStatus.UNAVAILABLE
	assert response.result == {}


def test_tenant_isolation_never_returns_other_tenant_assessment():
	store = AssessmentStore(_assessment(tenant_id="tenant:other"))
	response = RiskIntelligenceEngine(PAMHASafetyProvider(store)).evaluate(
		_context(tenant=TENANT), ConsentVerifier(True),
	)

	assert response.status == EngineResponseStatus.WITHHELD
	assert response.result == {}


def test_operations_expose_authenticated_risk_assessment_route():
	verifier = ConsentVerifier(True)
	engine = RiskIntelligenceEngine(
		PAMHASafetyProvider(AssessmentStore(_assessment())),
		consent_verifier=verifier,
	)

	operations = engine.operations()

	assert len(operations) == 1
	operation = operations[0]
	assert operation.path == RISK_ROUTE
	assert operation.path == "/v1/engines/risk_intelligence/assessments"
	assert operation.engine_id == "risk_intelligence"
	assert operation.required_scope == RISK_REQUIRED_SCOPE
	assert operation.required_scope == "risk:assess"
	assert operation.purpose == RISK_PURPOSE
	assert operation.subject_scoped is True
	assert operation.consent_verifier is verifier

	response = operation.handler(_context(), {})
	assert response.status == EngineResponseStatus.COMPLETED
