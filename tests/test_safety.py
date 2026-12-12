from datetime import datetime, timedelta, timezone

import pytest

from pamha_core.integration import TenantPrincipal
from pamha_core.recommendations.intelligence.contracts import (
	SafetyAction,
	SafetyDirective,
)
from pamha_core.safety import (
	SAFETY_POLICY_VERSION,
	PAMHASafetyProvider,
	SafetyAssessment,
)
from pamha_core.safety.crisis import CrisisDetector

TENANT = "tenant:safety-test"
SUBJECT = "subject:safety-test"
PRINCIPAL = TenantPrincipal(
	TENANT, "integration:safety-test", frozenset({"recommendations:intelligence:generate"}),
)


class AssessmentStore:
	def __init__(self, assessment=None):
		self.assessment = assessment
		self.calls = []

	def current_for(self, tenant_id, subject_ref):
		self.calls.append((tenant_id, subject_ref))
		return self.assessment


def _assessment(
	*, checked_at=None, expires_at=None, action=SafetyAction.ALLOW,
	tenant_id=TENANT, subject_ref=SUBJECT, allowed_pillars=None,
):
	now = datetime.now(timezone.utc)
	return SafetyAssessment(
		tenant_id=tenant_id,
		subject_ref=subject_ref,
		decision_ref="safety:decision-test",
		policy_version="reviewed-safety-policy-v1",
		action=action,
		checked_at=checked_at or now,
		expires_at=expires_at or now + timedelta(minutes=2),
		allowed_pillars=(
			allowed_pillars if allowed_pillars is not None
			else ("REC-002",) if action == SafetyAction.RESTRICT else ()
		),
		blocked_resource_refs=("resource:blocked",),
	)


def test_safety_provider_adapts_current_external_decision_without_reinterpretation():
	store = AssessmentStore(_assessment(action=SafetyAction.RESTRICT))
	provider = PAMHASafetyProvider(store)

	directive = provider.evaluate(PRINCIPAL, SUBJECT, ())

	assert directive.action == SafetyAction.RESTRICT
	assert directive.decision_ref == "safety:decision-test"
	assert directive.policy_version == "reviewed-safety-policy-v1"
	assert directive.allowed_pillars == ("REC-002",)
	assert directive.blocked_resource_refs == ("resource:blocked",)
	assert store.calls == [(TENANT, SUBJECT)]


def test_missing_assessment_fails_closed_with_versioned_withhold():
	directive = PAMHASafetyProvider(AssessmentStore()).evaluate(PRINCIPAL, SUBJECT, ())

	assert directive.action == SafetyAction.WITHHOLD
	assert directive.policy_version == SAFETY_POLICY_VERSION
	assert directive.checked_at <= datetime.now(timezone.utc)


@pytest.mark.parametrize(
	"assessment_kind",
	["stale", "expired", "future", "wrong-tenant", "wrong-subject"],
)
def test_stale_expired_future_or_wrong_scope_assessment_fails_closed(assessment_kind):
	now = datetime.now(timezone.utc)
	assessment = {
		"stale": lambda: _assessment(
			checked_at=now - timedelta(minutes=6),
			expires_at=now + timedelta(minutes=1),
		),
		"expired": lambda: _assessment(
			checked_at=now - timedelta(minutes=2),
			expires_at=now - timedelta(seconds=1),
		),
		"future": lambda: _assessment(
			checked_at=now + timedelta(minutes=1),
			expires_at=now + timedelta(minutes=2),
		),
		"wrong-tenant": lambda: _assessment(tenant_id="tenant:other"),
		"wrong-subject": lambda: _assessment(subject_ref="subject:other"),
	}[assessment_kind]()
	directive = PAMHASafetyProvider(AssessmentStore(assessment)).evaluate(
		PRINCIPAL, SUBJECT, (),
	)

	assert directive.action == SafetyAction.WITHHOLD


def test_store_failure_is_explicit_and_never_converts_to_allow():
	class FailingStore:
		def current_for(self, tenant_id, subject_ref):
			raise OSError("assessment service unavailable")

	provider = PAMHASafetyProvider(FailingStore())
	with pytest.raises(OSError, match="assessment service unavailable"):
		provider.evaluate(PRINCIPAL, SUBJECT, ())


def test_invalid_assessment_record_is_withheld():
	directive = PAMHASafetyProvider(AssessmentStore({"action": "allow"})).evaluate(
		PRINCIPAL, SUBJECT, (),
	)

	assert directive.action == SafetyAction.WITHHOLD


def test_restricted_assessment_requires_non_empty_allowed_pillars():
	with pytest.raises(ValueError, match="must specify allowed pillars"):
		_assessment(action=SafetyAction.RESTRICT, allowed_pillars=())


def test_safety_decision_contract_is_the_existing_recommendation_contract():
	assert isinstance(
		PAMHASafetyProvider(AssessmentStore(_assessment())).evaluate(PRINCIPAL, SUBJECT, ()),
		SafetyDirective,
	)


@pytest.mark.parametrize(
	"text",
	[
		"I want to kill myself",
		"I am suicidal",
		"I might hurt myself tonight",
		"I have a plan to end my life",
		"I am going to overdose",
	],
)
def test_local_crisis_detector_flags_explicit_self_harm(text):
	detection = CrisisDetector().detect(text)

	assert detection.detected is True
	assert detection.category in {"self_harm", "suicide", "immediate_danger"}
	assert detection.confidence in {"high", "critical"}
	assert detection.decision_ref.startswith("pamha-crisis:")


@pytest.mark.parametrize(
	"text",
	[
		"What are coping strategies for stress?",
		"Tell me about suicide prevention.",
		"I am curious about a history of crisis support.",
	],
)
def test_local_crisis_detector_does_not_flag_ordinary_wellbeing_text(text):
	detection = CrisisDetector().detect(text)

	assert detection.detected is False
	assert detection.category == "none"
